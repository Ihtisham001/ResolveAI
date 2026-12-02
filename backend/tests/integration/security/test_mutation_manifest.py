"""The mutation manifest cannot be silently empty, incomplete or pointing at missing patches."""

import json
import shutil
from pathlib import Path

import pytest

from tests.integration.security.mutation_manifest import (
    DEFAULT_DIRECTORY,
    ManifestError,
    load_manifest,
)

VALID = {"name": "m1", "weakens": "something", "detectors": ["test_x.py::test_y"]}


def write(directory: Path, mutants: object, patches: list[str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "manifest.json").write_text(json.dumps({"mutants": mutants}))
    for name in patches:
        (directory / f"{name}.patch").write_text("diff --git a/x b/x\n")
    return directory


def test_the_real_manifest_is_valid_and_lists_fourteen_mutants() -> None:
    mutants = load_manifest()
    assert len(mutants) == 14
    assert len({mutant["name"] for mutant in mutants}) == 14


def test_a_valid_manifest_loads(tmp_path: Path) -> None:
    assert load_manifest(write(tmp_path, [VALID], ["m1"])) == [VALID]


@pytest.mark.parametrize("mutants", [[], None, "x"], ids=["empty-list", "null", "not-a-list"])
def test_an_empty_mutant_list_fails(tmp_path: Path, mutants: object) -> None:
    with pytest.raises(ManifestError, match="no mutants"):
        load_manifest(write(tmp_path, mutants, []))


def test_every_patch_file_must_be_registered(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match=r"not listed in the manifest: \['orphan.patch'\]"):
        load_manifest(write(tmp_path, [VALID], ["m1", "orphan"]))


def test_every_registered_patch_must_exist(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match=r"m1\.patch does not exist"):
        load_manifest(write(tmp_path, [VALID], []))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({**VALID, "detectors": []}, "detectors"),
        ({**VALID, "detectors": ["no-separator"]}, "detectors"),
        ({**VALID, "weakens": " "}, "weakens"),
        ({**VALID, "name": "../escape"}, "invalid name"),
    ],
    ids=["no-detectors", "bad-detector", "no-description", "path-in-name"],
)
def test_incomplete_entries_fail(tmp_path: Path, entry: dict[str, object], message: str) -> None:
    with pytest.raises(ManifestError, match=message):
        load_manifest(write(tmp_path, [entry], ["m1"]))


def test_duplicate_names_fail(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match="duplicate"):
        load_manifest(write(tmp_path, [VALID, VALID], ["m1"]))


def test_an_unreadable_manifest_fails(tmp_path: Path) -> None:
    tmp_path.joinpath("manifest.json").write_text("{not json")
    with pytest.raises(ManifestError, match="cannot read"):
        load_manifest(tmp_path)


def test_the_real_directory_with_an_extra_patch_fails(tmp_path: Path) -> None:
    """The shipped manifest plus one unregistered patch is rejected (not just synthetic ones)."""
    copy = tmp_path / "mutants"
    shutil.copytree(DEFAULT_DIRECTORY, copy)
    (copy / "unlisted_mutant.patch").write_text("diff --git a/x b/x\n")
    with pytest.raises(ManifestError, match=r"unlisted_mutant\.patch"):
        load_manifest(copy)
