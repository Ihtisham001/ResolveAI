import atexit
import shutil
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Environment, Settings
from app.main import create_app

# Attachment files written by tests go to a throwaway directory, removed when the run ends,
# never to backend/uploads or a developer's real storage.
TEST_ATTACHMENTS_DIR = Path(tempfile.mkdtemp(prefix="resolveai-test-attachments-"))
atexit.register(shutil.rmtree, TEST_ATTACHMENTS_DIR, ignore_errors=True)


def make_settings(**overrides: Any) -> Settings:
    """Settings isolated from the developer's real .env file.

    Secrets that test scripts may export from .env (RESOLVEAI_JWT_SECRET) are reset too: a test
    gets a JWT secret only when it asks for one (see tests/auth_support.py).
    """
    values: dict[str, Any] = {
        "environment": Environment.TEST,
        "jwt_secret": None,
        "attachments_dir": TEST_ATTACHMENTS_DIR,
        "attachments_enabled": True,
        **overrides,
    }
    return Settings(_env_file=None, **values)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    # raise_server_exceptions=False lets us assert on the real 500 response.
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def client_factory() -> Callable[..., TestClient]:
    def _make(**overrides: Any) -> TestClient:
        return TestClient(create_app(make_settings(**overrides)), raise_server_exceptions=False)

    return _make
