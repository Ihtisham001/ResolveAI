"""The frontend's OpenAPI snapshot matches the backend (P2-T7.3).

If this fails, the API changed: run ``infra/scripts/export-openapi.sh`` (repo root), which rewrites
``frontend/src/lib/api/openapi.json`` and the generated TypeScript types, and commit both.
"""

import os

import pytest

from tests.openapi_snapshot import SNAPSHOT_PATH, build_openapi, render

FIX = "run infra/scripts/export-openapi.sh and commit the regenerated files"


def test_frontend_snapshot_matches_the_api() -> None:
    assert SNAPSHOT_PATH.is_file(), f"{SNAPSHOT_PATH} is missing: {FIX}"
    assert SNAPSHOT_PATH.read_text(encoding="utf-8") == render(build_openapi()), (
        f"the API changed but the frontend snapshot did not: {FIX}"
    )


def test_snapshot_ignores_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings that would change the document must not leak in from .env or CI."""
    expected = render(build_openapi())
    monkeypatch.setenv("RESOLVEAI_APP_VERSION", "9.9.9")
    monkeypatch.setenv("RESOLVEAI_APP_NAME", "Something Else")
    monkeypatch.setenv("RESOLVEAI_API_V1_PREFIX", "/elsewhere")
    assert render(build_openapi()) == expected
    # The variables are still set for the rest of this test (only the build ignores them).
    assert os.environ["RESOLVEAI_APP_VERSION"] == "9.9.9"
