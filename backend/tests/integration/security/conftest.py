"""Fixtures of the security harness.

Inherits the integration fixtures (real PostgreSQL as the app role, Redis, ``migrated``) from
tests/integration/conftest.py. Every test here is marked ``security``; the mutation runner
(infra/scripts/security-mutation.sh) runs exactly this package.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.security.registry import Ctx
from tests.integration.security.world import World, build_world


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "/integration/security/" in str(item.path).replace("\\", "/"):
            item.add_marker(pytest.mark.security)
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="module")
def security_settings(urls: StackUrls, migrated: None) -> Settings:
    # No SMTP host: invitation links come back in the API response (DisabledMailer), so the
    # harness does not depend on Mailpit. Rate limits are lifted; throttling has its own tests.
    return auth_settings(
        database_url=urls.app_db,
        redis_url=urls.redis,
        auth_rate_limit_per_minute=100_000,
        import_uploads_per_hour=100_000,
        public_app_url="https://app.test/",
    )


@pytest.fixture(scope="module")
def tokens(security_settings: Settings) -> AccessTokenService:
    """The same signing key as the app under test (to forge validly signed tokens)."""
    return AccessTokenService(security_settings)


@pytest.fixture(scope="module")
def client(security_settings: Settings) -> Iterator[TestClient]:
    app = create_app(security_settings)
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as test:
        yield test


@pytest.fixture(scope="module")
def world(client: TestClient, tokens: AccessTokenService) -> World:
    """Organisations A and B, each with an admin, an agent, a customer and an invitation."""
    return build_world(client, tokens)


@pytest.fixture
def ctx_a(client: TestClient, tokens: AccessTokenService, world: World) -> Ctx:
    return Ctx(client, tokens, world.a)


@pytest.fixture
def ctx_b(client: TestClient, tokens: AccessTokenService, world: World) -> Ctx:
    return Ctx(client, tokens, world.b)
