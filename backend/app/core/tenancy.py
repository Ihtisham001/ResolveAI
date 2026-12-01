"""Organisation (tenant) scoping at the database level.

How it works (docs/DATABASE_DESIGN.md §5):

* Each tenant table has an ``organization_id`` column and a Row-Level Security policy comparing it
  to the transaction-local setting ``app.org_id``.
* Whenever a ``TenantSession`` begins a transaction, the ``after_begin`` hook runs
  ``set_config('app.org_id', <org or ''>, true)``. Passing ``true`` makes it transaction-local, the
  exact equivalent of ``SET LOCAL app.org_id = ...``. Unlike ``SET LOCAL``, ``set_config`` accepts a
  bind parameter, so no value is ever interpolated into SQL.
* Transaction-local settings end with the transaction (commit or rollback). The connection pool
  also rolls back every connection on return. A reused connection therefore never carries a
  previous request's organisation.
* The hook runs at the start of **every** transaction, including later transactions in the same
  session. When no organisation is bound it sets an empty value. That overwrites anything left
  on the connection, and the policies treat it as "no organisation", which matches no rows
  (fail closed).
"""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

TENANT_SETTING = "app.org_id"
_TENANT_INFO_KEY = "organization_id"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class TenantSession(Session):
    """Session class whose transactions always carry the bound organisation (or none)."""


@event.listens_for(TenantSession, "after_begin")
def _apply_tenant_context(
    session: Session, _transaction: SessionTransaction, connection: Connection
) -> None:
    org_id: uuid.UUID | None = session.info.get(_TENANT_INFO_KEY)
    connection.execute(
        text("SELECT set_config(:name, :value, true)"),
        {"name": TENANT_SETTING, "value": str(org_id) if org_id else ""},
    )


@dataclass(frozen=True)
class TenantContext:
    """The authenticated caller of one request (SYSTEM_ARCHITECTURE.md "Tenancy").

    Built only by the auth dependency from a verified access token plus a database check of the
    session, user and permissions version. Never constructed from request input. The organisation
    here is the only organisation a request may read or write.
    """

    organization_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    session_id: uuid.UUID
    permissions_version: int
    permissions: frozenset[str]

    def has(self, *permissions: str) -> bool:
        """True if the caller holds every one of ``permissions``."""
        return all(permission in self.permissions for permission in permissions)


def bind_tenant(session: AsyncSession, organization_id: uuid.UUID) -> None:
    """Scope all subsequent transactions of ``session`` to one organisation.

    Rules (each prevents a way of reading data outside the organisation's RLS scope):

    * Call it before the session starts a transaction. Changing scope mid-transaction would leave
      earlier statements under a different organisation.
    * **One session = one organisation.** A session that was bound to an organisation can never
      be re-bound to a different one, even after a commit. Objects loaded earlier stay in the
      session's identity map (``expire_on_commit=False``), and ``session.get()`` or relationship
      access can return them without any SQL, so RLS would not apply. Use a new session per
      organisation (e.g. per request or per job). Re-binding the same organisation is allowed.
    """
    if not isinstance(organization_id, uuid.UUID):
        raise TypeError("organization_id must be a uuid.UUID")
    current = session.info.get(_TENANT_INFO_KEY)
    if current is not None and current != organization_id:
        raise RuntimeError(
            "session is already bound to another organisation; use a new session per organisation"
        )
    if session.in_transaction():
        raise RuntimeError("bind_tenant() must be called before the session's transaction begins")
    session.info[_TENANT_INFO_KEY] = organization_id


def bound_tenant(session: AsyncSession) -> uuid.UUID | None:
    org_id: uuid.UUID | None = session.info.get(_TENANT_INFO_KEY)
    return org_id


def tenant_rls_statements(table: str, column: str = "organization_id") -> list[str]:
    """DDL that puts a table under organisation isolation (used by migrations).

    ``FORCE`` applies the policy to the table owner too. ``NULLIF(..., '')`` turns "no
    organisation" into NULL, and a comparison with NULL matches nothing.
    """
    for name in (table, column):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"invalid SQL identifier: {name!r}")
    scope = f"{column} = NULLIF(current_setting('{TENANT_SETTING}', true), '')::uuid"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} USING ({scope}) WITH CHECK ({scope})",
    ]


__all__ = [
    "TENANT_SETTING",
    "TenantContext",
    "TenantSession",
    "bind_tenant",
    "bound_tenant",
    "tenant_rls_statements",
]
