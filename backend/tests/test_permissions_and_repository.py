"""P2-T4 building blocks without I/O: TenantContext, require() and the repository base."""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import register_exception_handlers
from app.core.repository import TenantRepository
from app.core.tenancy import TenantContext, bind_tenant
from app.modules.auth.dependencies import current_context, require
from app.modules.auth.permissions import PERMISSIONS
from app.modules.customers.models import Customer
from app.modules.users.models import Permission


def context(org: uuid.UUID | None = None, *permissions: str) -> TenantContext:
    return TenantContext(
        organization_id=org or uuid.uuid4(),
        user_id=uuid.uuid4(),
        role="agent",
        session_id=uuid.uuid4(),
        permissions_version=1,
        permissions=frozenset(permissions),
    )


class CustomerRepository(TenantRepository[Customer]):
    model = Customer


# ---------------------------------------------------------------------------------- context


def test_context_has_requires_every_permission() -> None:
    ctx = context(None, "kb.read", "ai.view")
    assert ctx.has("kb.read")
    assert ctx.has("kb.read", "ai.view")
    assert not ctx.has("kb.read", "kb.manage")


def test_context_is_immutable() -> None:
    ctx = context(None, "kb.read")
    with pytest.raises(AttributeError):
        ctx.organization_id = uuid.uuid4()  # type: ignore[misc]


# ---------------------------------------------------------------------------------- require()


def test_require_rejects_unknown_or_missing_permission_keys() -> None:
    with pytest.raises(ValueError, match="unknown permission"):
        require("tickets.read.everything")
    with pytest.raises(ValueError, match="unknown permission"):
        require("kb.read", "kb.delete")
    with pytest.raises(ValueError, match="at least one"):
        require()


def test_catalogue_has_the_nineteen_documented_permissions() -> None:
    assert len(PERMISSIONS) == 19


def app_with_context(ctx: TenantContext) -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    async def fixed_context() -> TenantContext:
        return ctx

    app.dependency_overrides[current_context] = fixed_context

    @app.get("/one", dependencies=[require("kb.read")])
    async def one() -> dict[str, str]:
        return {"ok": "one"}

    @app.get("/all", dependencies=[require("kb.read", "kb.manage")])
    async def all_of() -> dict[str, str]:
        return {"ok": "all"}

    return TestClient(app, raise_server_exceptions=False)


def test_require_allows_a_caller_with_the_permission() -> None:
    client = app_with_context(context(None, "kb.read"))
    assert client.get("/one").status_code == 200


def test_require_needs_all_listed_permissions() -> None:
    assert app_with_context(context(None, "kb.read")).get("/all").status_code == 403
    assert app_with_context(context(None, "kb.read", "kb.manage")).get("/all").status_code == 200


def test_require_denies_a_caller_without_permissions() -> None:
    response = app_with_context(context(None)).get("/one")
    assert response.status_code == 403
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"].endswith("#forbidden")


# ------------------------------------------------------------------------------ repository


def test_repository_model_must_be_tenant_scoped() -> None:
    with pytest.raises(TypeError, match="organization_id"):

        class GlobalRepository(TenantRepository[Permission]):  # permissions are global
            model = Permission


def test_repository_requires_a_tenant_context() -> None:
    bad: Any = {"organization_id": uuid.uuid4()}
    with pytest.raises(TypeError, match="TenantContext"):
        CustomerRepository(AsyncSession(), bad)


def test_repository_binds_an_unbound_session_to_the_context() -> None:
    session = AsyncSession()
    ctx = context()
    CustomerRepository(session, ctx)
    assert session.info["organization_id"] == ctx.organization_id


def test_repository_refuses_a_session_bound_to_another_organisation() -> None:
    session = AsyncSession()
    bind_tenant(session, uuid.uuid4())
    with pytest.raises(RuntimeError, match="different organisation"):
        CustomerRepository(session, context())


def test_every_query_starts_filtered_by_the_organisation() -> None:
    ctx = context()
    repository = CustomerRepository(AsyncSession(), ctx)
    compiled = repository._select().compile()
    assert "WHERE customers.organization_id = :organization_id_1" in str(compiled)
    assert compiled.params == {"organization_id_1": ctx.organization_id}


def test_add_fills_in_the_context_organisation() -> None:
    ctx = context()
    repository = CustomerRepository(AsyncSession(), ctx)
    customer = repository.add(Customer(email="a@example.test"))
    assert customer.organization_id == ctx.organization_id


def test_add_refuses_an_entity_of_another_organisation() -> None:
    repository = CustomerRepository(AsyncSession(), context())
    with pytest.raises(ValueError, match="different organisation"):
        repository.add(Customer(organization_id=uuid.uuid4(), email="b@example.test"))
