"""Security mutation testing: prove the harness detects deliberately weakened controls.

For each mutant in backend/tests/integration/security/mutants/manifest.json:

1. copy backend/ (without virtualenv and caches) into a fresh temporary directory,
2. apply the mutant's patch there (the real working tree is never modified),
3. run the security harness against the copy, with the real PostgreSQL/Redis stack,
4. classify the run from pytest's exit code and JUnit report:

   CAUGHT        tests failed (exit 1), no setup errors, the full suite ran, and at least one of
                 the mutant's declared detector tests failed
   SURVIVED      every test passed, or only tests other than the detectors failed
   BROKEN_PATCH  the patch no longer applies (the code it targets changed): fix the mutant
   INVALID       anything that makes the run meaningless: setup/fixture errors, collection or
                 usage errors, skipped tests (stack unreachable), a different number of tests
                 than the baseline, a timeout, a missing report, or code imported from
                 outside the copy

A baseline run without any patch must pass first; otherwise every mutant would look caught.
Exit status 0 only if the baseline is clean and every mutant is CAUGHT.

Usage (repo root; the stack and the test environment variables are set up by
security-mutation.sh):  python3 infra/scripts/security_mutation.py --python backend/.venv/bin/python
"""

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET  # parses pytest's own JUnit report, never external input
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
HARNESS = "tests/integration/security"
MANIFEST = BACKEND / HARNESS / "mutants" / "manifest.json"
VALIDATOR = BACKEND / HARNESS / "mutation_manifest.py"
IGNORE = shutil.ignore_patterns(
    ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "htmlcov", ".coverage*"
)
TIMEOUT_SECONDS = 900
GIT = shutil.which("git") or "git"


@dataclass
class Run:
    exit_code: int | None
    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    failed_ids: list[str] = field(default_factory=list)
    note: str = ""


def copy_backend(root: Path) -> Path:
    target = root / "backend"
    shutil.copytree(BACKEND, target, ignore=IGNORE)
    return target


def node_id(case: ET.Element) -> str:
    classname = case.get("classname", "")
    module, _, cls = (
        classname.rpartition(".") if "Test" in classname.rsplit(".", 1)[-1] else (classname, "", "")
    )
    path = module.replace(".", "/") + ".py"
    return "::".join(part for part in (path, cls, case.get("name", "")) if part)


def run_harness(python: str, backend: Path, report: Path) -> Run:
    # Every subprocess below runs a fixed argument list (our interpreter, pytest, git) on paths
    # this script created; nothing comes from external input.
    probe = subprocess.run(  # noqa: S603 - the copy, not the editable install, must provide `app`
        [python, "-c", "import app, sys; sys.stdout.write(app.__file__)"],
        cwd=backend, capture_output=True, text=True, check=False,
        env={**os.environ, "PYTHONPATH": str(backend)},
    )  # fmt: skip
    if probe.returncode != 0 or not Path(probe.stdout).resolve().is_relative_to(backend.resolve()):
        return Run(None, note=f"`app` imported from {probe.stdout or probe.stderr!r}")
    env = {**os.environ, "PYTHONPATH": str(backend), "PYTHONDONTWRITEBYTECODE": "1"}
    command = [python, "-m", "pytest", HARNESS, "-q", "-p", "no:cacheprovider",
               f"--junitxml={report}", "-o", "junit_family=xunit2"]  # fmt: skip
    try:
        completed = subprocess.run(  # noqa: S603 - fixed pytest command line
            command, cwd=backend, env=env, capture_output=True, text=True,
            timeout=TIMEOUT_SECONDS, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return Run(None, note=f"timed out after {TIMEOUT_SECONDS}s")
    if not report.exists():
        tail = completed.stdout[-2000:] + completed.stderr[-2000:]
        return Run(completed.returncode, note=f"no JUnit report; output tail:\n{tail}")
    root = ET.parse(report).getroot()  # noqa: S314 - our own pytest report
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    run = Run(completed.returncode)
    for suite in suites:
        run.tests += int(suite.get("tests", 0))
        run.failures += int(suite.get("failures", 0))
        run.errors += int(suite.get("errors", 0))
        run.skipped += int(suite.get("skipped", 0))
        for case in suite.iter("testcase"):
            if case.find("failure") is not None:
                run.failed_ids.append(node_id(case))
    return run


def invalid_reason(run: Run, baseline_tests: int | None) -> str | None:
    if run.exit_code not in (0, 1):
        return run.note or f"pytest exit code {run.exit_code} (collection/usage/internal error)"
    if run.errors:
        return f"{run.errors} setup/teardown error(s)"
    if run.skipped:
        return f"{run.skipped} skipped test(s): is the Docker stack reachable?"
    if run.tests == 0:
        return "no tests ran"
    if baseline_tests is not None and run.tests != baseline_tests:
        return f"{run.tests} tests ran, baseline ran {baseline_tests}"
    return None


def load_validated_manifest() -> list[dict[str, Any]]:
    """The manifest, validated by the harness's own module (shared with its tests)."""
    spec = importlib.util.spec_from_file_location("mutation_manifest", VALIDATOR)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load {VALIDATOR}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mutants: list[dict[str, Any]] = module.load_manifest(MANIFEST.parent)
    return mutants


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--python", required=True, help="interpreter with the backend deps")
    parser.add_argument("--report", type=Path, help="write a JSON summary here")
    parser.add_argument("--only", nargs="*", help="run only these mutants")
    args = parser.parse_args()
    python = shutil.which(args.python) or args.python
    if not Path(python).is_file():
        parser.error(f"interpreter not found: {args.python}")
    args.python = str(Path(python).absolute())  # not resolve(): keep the venv symlink

    try:
        manifest = load_validated_manifest()
    except ValueError as error:  # ManifestError: empty, unregistered or missing patches
        print(f"MANIFEST INVALID: {error}", file=sys.stderr)
        return 2
    if args.only is not None:
        if not args.only:
            parser.error("--only needs at least one mutant name")
        unknown = set(args.only) - {m["name"] for m in manifest}
        if unknown:
            parser.error(f"unknown mutants: {sorted(unknown)}")
        manifest = [m for m in manifest if m["name"] in args.only]

    results: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="resolveai-mutation-") as tmp:
        base_dir = Path(tmp) / "baseline"
        started = time.monotonic()
        baseline = run_harness(args.python, copy_backend(base_dir), base_dir / "junit.xml")
        reason = invalid_reason(baseline, None) or (
            f"{baseline.failures} failure(s): {baseline.failed_ids[:5]}"
            if baseline.failures
            else None
        )
        print(f"baseline: {baseline.tests} tests, {time.monotonic() - started:.0f}s", flush=True)
        if reason:
            print(f"BASELINE INVALID: {reason}", file=sys.stderr)
            return 2

        for mutant in manifest:
            name = mutant["name"]
            work = Path(tmp) / name
            backend = copy_backend(work)
            patch = MANIFEST.parent / f"{name}.patch"
            started = time.monotonic()
            applied = subprocess.run(  # noqa: S603 - fixed git command, our own patch file
                [GIT, "apply", "-p1", "--whitespace=nowarn", str(patch)],
                cwd=work, capture_output=True, text=True, check=False,
            )  # fmt: skip
            if applied.returncode != 0:
                status, detail = "BROKEN_PATCH", applied.stderr.strip()
            else:
                run = run_harness(args.python, backend, work / "junit.xml")
                invalid = invalid_reason(run, baseline.tests)
                detected = sorted(
                    test for test in run.failed_ids
                    if any(d in test for d in mutant["detectors"])
                )  # fmt: skip
                if invalid:
                    status, detail = "INVALID", invalid
                elif run.exit_code == 0 or not detected:
                    status = "SURVIVED"
                    detail = f"failed (not detectors): {run.failed_ids}" if run.failed_ids else ""
                else:
                    status = "CAUGHT"
                    detail = f"{len(run.failed_ids)} failed, detectors: {detected[:3]}"
            seconds = time.monotonic() - started
            print(f"{status:<13} {name:<32} {seconds:5.0f}s  {detail}", flush=True)
            results.append({"name": name, "weakens": mutant["weakens"], "status": status,
                            "detail": detail})  # fmt: skip

    caught = sum(1 for r in results if r["status"] == "CAUGHT")
    print(f"\n{caught}/{len(results)} mutants caught (baseline {baseline.tests} tests passing)")
    if args.report:
        args.report.write_text(json.dumps({"baseline_tests": baseline.tests,
                                           "results": results}, indent=2))  # fmt: skip
    if not results:  # never report success for a run that tested nothing
        print("no mutants were run", file=sys.stderr)
        return 2
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
