"""Organisation-scoped repository base (DATABASE_DESIGN.md §5, layer 1 of 4).

Every repository for a tenant-owned table subclasses ``TenantRepository`` and sets ``model``:

    class CustomerRepository(TenantRepository[Customer]):
        model = Customer

Guarantees (each tested in tests/integration/test_tenant_repository.py):

* A repository needs a ``TenantContext``. Its session is bound to that context's organisation
  (it binds an unbound session, and refuses a session bound to another organisation), so RLS
  applies to everything it runs.
* Queries start from ``self._select()``, which already filters on ``organization_id``. There is no
  unscoped query method. RLS (layer 2) still applies if a subclass forgets to use it.
* ``get()`` always issues a filtered ``SELECT``; it never uses ``session.get()``, which can answer
  from the identity map without SQL (and therefore without RLS).
* ``add()`` fills in the context's organisation and refuses an object that names another one.
* Not found and "belongs to another organisation" look the same: ``None`` / 404.

Repositories never decide permissions (SYSTEM_ARCHITECTURE.md §3); that is the router's
``require()`` dependency and the service's job.
"""

import uuid
from collections.abc import Sequence
from typing import Any, ClassVar, cast

from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.errors import NotFoundError
from app.core.tenancy import TenantContext, bind_tenant, bound_tenant


class TenantRepository[ModelT]:
    model: ClassVar[type[Any]]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        model = cls.__dict__.get("model")
        if model is None:
            return  # an intermediate abstract base
        for column in ("id", "organization_id"):
            if not isinstance(getattr(model, column, None), InstrumentedAttribute):
                raise TypeError(f"{cls.__name__}.model must have an ORM column {column!r}")

    def __init__(self, session: AsyncSession, context: TenantContext) -> None:
        if not isinstance(context, TenantContext):
            raise TypeError("a TenantContext is required")
        bound = bound_tenant(session)
        if bound is None:
            bind_tenant(session, context.organization_id)
        elif bound != context.organization_id:
            raise RuntimeError("the session is bound to a different organisation")
        self._session = session
        self._context = context

    @property
    def context(self) -> TenantContext:
        return self._context

    @property
    def _organization_column(self) -> ColumnElement[uuid.UUID]:
        return cast(ColumnElement[uuid.UUID], self.model.organization_id)

    def _select(self) -> Select[ModelT]:
        """``SELECT model WHERE organization_id = :org``: the starting point of every query."""
        statement: Select[ModelT] = select(self.model)
        return statement.where(self._organization_column == self._context.organization_id)

    async def _all(self, statement: Select[ModelT]) -> Sequence[ModelT]:
        return (await self._session.execute(statement)).scalars().all()

    async def _one_or_none(self, statement: Select[ModelT]) -> ModelT | None:
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get(self, entity_id: uuid.UUID) -> ModelT | None:
        """The row with ``entity_id`` in the context's organisation, or None."""
        return await self._one_or_none(self._select().where(self.model.id == entity_id))

    async def get_or_404(self, entity_id: uuid.UUID) -> ModelT:
        entity = await self.get(entity_id)
        if entity is None:
            raise NotFoundError()
        return entity

    def add(self, entity: ModelT) -> ModelT:
        """Stage ``entity`` for insert in the context's organisation (the caller commits)."""
        current = getattr(entity, "organization_id", None)
        if current is None:
            setattr(entity, "organization_id", self._context.organization_id)  # noqa: B010
        elif current != self._context.organization_id:
            raise ValueError("the entity belongs to a different organisation")
        self._session.add(entity)
        return entity


__all__ = ["TenantRepository"]
