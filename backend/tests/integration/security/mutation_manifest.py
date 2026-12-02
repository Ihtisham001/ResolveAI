"""Load and validate the mutation manifest (mutants/manifest.json). Standard library only.

Used by infra/scripts/security_mutation.py (loaded by file path, under ``python -I``) and by
test_mutation_manifest.py. A manifest is valid only if:

* it lists at least one mutant;
* every mutant has a unique name, a description (``weakens``) and at least one detector;
* every listed mutant has its ``<name>.patch`` file;
* every ``*.patch`` file in the directory is listed (no patch is silently skipped).
"""

import json
from pathlib import Path
from typing import Any

MANIFEST_NAME = "manifest.json"
DEFAULT_DIRECTORY = Path(__file__).resolve().parent / "mutants"


class ManifestError(ValueError):
    """The manifest cannot be trusted; the mutation run must fail."""


def load_manifest(directory: Path = DEFAULT_DIRECTORY) -> list[dict[str, Any]]:
    path = directory / MANIFEST_NAME
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"cannot read {path}: {error}") from error
    mutants = data.get("mutants") if isinstance(data, dict) else None
    if not isinstance(mutants, list) or not mutants:
        raise ManifestError(f"{path} lists no mutants")

    problems: list[str] = []
    names: list[str] = []
    for index, mutant in enumerate(mutants):
        if not isinstance(mutant, dict):
            problems.append(f"entry {index} is not an object")
            continue
        name = mutant.get("name")
        if not isinstance(name, str) or not name or "/" in name or name.startswith("."):
            problems.append(f"entry {index} has an invalid name: {name!r}")
            continue
        names.append(name)
        if not isinstance(mutant.get("weakens"), str) or not mutant["weakens"].strip():
            problems.append(f"{name}: missing 'weakens' description")
        detectors = mutant.get("detectors")
        if (
            not isinstance(detectors, list)
            or not detectors
            or not all(isinstance(d, str) and "::" in d for d in detectors)
        ):
            problems.append(f"{name}: 'detectors' must be a non-empty list of test ids")
        if not (directory / f"{name}.patch").is_file():
            problems.append(f"{name}: patch file {name}.patch does not exist")

    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        problems.append(f"duplicate mutant names: {duplicates}")
    unregistered = sorted(
        patch.name for patch in directory.glob("*.patch") if patch.stem not in set(names)
    )
    if unregistered:
        problems.append(f"patch files not listed in the manifest: {unregistered}")
    if problems:
        raise ManifestError("; ".join(problems))
    return mutants
