"""The mutation runner's verdict: only a run in which every mutant is CAUGHT exits 0.

A patch that no longer applies (BROKEN_PATCH), a meaningless run (INVALID) or a mutant the
harness misses (SURVIVED) must each fail the run; none of them may count as a success. The
runner (infra/scripts/security_mutation.py) is driven end to end with real ``git apply`` and the
real manifest validation, on a tiny backend copy; only the pytest harness run is replaced.
"""

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

RUNNER = Path(__file__).resolve().parents[2] / "infra" / "scripts" / "security_mutation.py"
DETECTOR = "tests/integration/security/test_x.py::test_detects"
TESTS = 7

ORIGINAL = "def check(user):\n    if not user.allowed:\n        raise PermissionError\n"
APPLIES = """\
diff --git a/backend/app/guard.py b/backend/app/guard.py
--- a/backend/app/guard.py
+++ b/backend/app/guard.py
@@ -1,3 +1,3 @@
 def check(user):
-    if not user.allowed:
+    if False:  # MUTANT
         raise PermissionError
"""
# Its context names code that is not there any more, as after a refactor of the target.
BROKEN = APPLIES.replace(" def check(user):", " def check(user, scope):")


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("security_mutation_under_test", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    backend = tmp_path / "backend"
    (backend / "app").mkdir(parents=True)
    (backend / "app" / "guard.py").write_text(ORIGINAL)
    monkeypatch.setattr(module, "BACKEND", backend)
    monkeypatch.setattr(module, "MANIFEST", tmp_path / "mutants" / "manifest.json")
    return module


def mutants(tmp_path: Path, patches: dict[str, str]) -> None:
    directory = tmp_path / "mutants"
    directory.mkdir()
    entries = [{"name": name, "weakens": "the guard", "detectors": [DETECTOR]} for name in patches]
    (directory / "manifest.json").write_text(json.dumps({"mutants": entries}))
    for name, patch in patches.items():
        (directory / f"{name}.patch").write_text(patch)


def harness(runner: ModuleType, mutant_run: Callable[[], Any]) -> None:
    """The baseline passes every test; a mutant copy (patch applied) gets ``mutant_run()``."""

    def run_harness(python: str, backend: Path, report: Path) -> Any:
        if backend.parent.name == "baseline":
            return runner.Run(0, tests=TESTS)
        assert "MUTANT" in (backend / "app" / "guard.py").read_text()  # the patch is applied
        return mutant_run()

    setattr(runner, "run_harness", run_harness)  # noqa: B010 - replace the pytest run only


def caught(runner: ModuleType) -> Any:
    return runner.Run(1, tests=TESTS, failures=1, failed_ids=[DETECTOR])


def run_main(
    runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, list[str]]:
    report = tmp_path / "report.json"
    argv = ["security_mutation.py", "--python", sys.executable, "--report", str(report)]
    monkeypatch.setattr(sys, "argv", argv)
    code: int = runner.main()
    return code, [result["status"] for result in json.loads(report.read_text())["results"]]


def test_every_mutant_caught_is_the_only_success(
    runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mutants(tmp_path, {"one": APPLIES, "two": APPLIES})
    harness(runner, lambda: caught(runner))
    assert run_main(runner, tmp_path, monkeypatch) == (0, ["CAUGHT", "CAUGHT"])


def test_a_patch_that_no_longer_applies_fails_the_run(
    runner: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mutants(tmp_path, {"stale": BROKEN})
    harness(runner, lambda: pytest.fail("a broken patch must never reach the harness"))
    assert run_main(runner, tmp_path, monkeypatch) == (1, ["BROKEN_PATCH"])
    assert "0/1 mutants caught" in capsys.readouterr().out


def test_a_broken_patch_is_not_hidden_by_caught_mutants(
    runner: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mutants(tmp_path, {"one": APPLIES, "stale": BROKEN, "two": APPLIES})
    harness(runner, lambda: caught(runner))
    assert run_main(runner, tmp_path, monkeypatch) == (1, ["CAUGHT", "BROKEN_PATCH", "CAUGHT"])
    assert "2/3 mutants caught" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("mutant_run", "status"),
    [
        (lambda r: r.Run(0, tests=TESTS), "SURVIVED"),
        (lambda r: r.Run(1, tests=TESTS, failures=1, failed_ids=["t.py::test_other"]), "SURVIVED"),
        (lambda r: r.Run(1, tests=TESTS, failures=1, skipped=2, failed_ids=[DETECTOR]), "INVALID"),
        (lambda r: r.Run(1, tests=TESTS - 1, failures=1, failed_ids=[DETECTOR]), "INVALID"),
        (lambda r: r.Run(None, note="timed out"), "INVALID"),
    ],
    ids=["all-pass", "only-other-tests-fail", "skipped-tests", "fewer-tests", "timeout"],
)
def test_survived_and_invalid_mutants_fail_the_run(
    runner: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutant_run: Callable[[ModuleType], Any],
    status: str,
) -> None:
    mutants(tmp_path, {"one": APPLIES, "two": APPLIES})
    runs = iter([caught(runner), mutant_run(runner)])
    harness(runner, lambda: next(runs))
    assert run_main(runner, tmp_path, monkeypatch) == (1, ["CAUGHT", status])
