"""OpenAPI snapshot shared with the frontend (P2-T7.3).

The frontend generates its TypeScript API types from a committed copy of the backend's OpenAPI
document (``frontend/src/lib/api/openapi.json``). ``tests/test_openapi_snapshot.py`` fails when the
copy no longer matches the code, so the two cannot drift apart unnoticed.

The document is built from default settings only: every ``RESOLVEAI_*`` environment variable is
removed while the app is created, because some of them change the document
(``RESOLVEAI_APP_VERSION`` changes ``info.version``; ``RESOLVEAI_API_V1_PREFIX`` changes every
path). A developer's ``.env`` or CI configuration therefore can never make the snapshot differ
between machines.

Update both generated files (snapshot + TypeScript types) with:
    infra/scripts/export-openapi.sh
"""

import argparse
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.main import create_app
from tests.conftest import make_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_PATH = REPO_ROOT / "frontend" / "src" / "lib" / "api" / "openapi.json"
ENV_PREFIX = "RESOLVEAI_"


@contextmanager
def without_resolveai_environment() -> Iterator[None]:
    """Temporarily remove every RESOLVEAI_* variable from the process environment."""
    saved = {key: value for key, value in os.environ.items() if key.startswith(ENV_PREFIX)}
    for key in saved:
        del os.environ[key]
    try:
        yield
    finally:
        os.environ.update(saved)


def build_openapi() -> dict[str, Any]:
    """The OpenAPI document of the app as built from default settings."""
    with without_resolveai_environment():
        document: dict[str, Any] = create_app(make_settings()).openapi()
    return document


def render(document: dict[str, Any]) -> str:
    """Stable text form: sorted keys, two-space indent, trailing newline."""
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the frontend's OpenAPI snapshot.")
    parser.add_argument("--write", action="store_true", help=f"write {SNAPSHOT_PATH}")
    args = parser.parse_args()
    text = render(build_openapi())
    if args.write:
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(text, encoding="utf-8")
        print(f"wrote {SNAPSHOT_PATH.relative_to(REPO_ROOT)}")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
