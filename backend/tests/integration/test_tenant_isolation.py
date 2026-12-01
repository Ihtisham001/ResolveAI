"""Organisation isolation through Row-Level Security and transaction-local context.

Focus: context must never leak between requests, including when the SAME pooled server connection
is reused, after rollbacks, and under concurrency.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Database
from app.core.tenancy import bind_tenant
from tests.integration.conftest import new_org

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def tenant_session(db: Database, org: uuid.UUID | None) -> AsyncSession:
    session = db.sessionmaker()
    if org is not None:
        bind_tenant(session, org)
    return session


async def visible(db: Database, org: uuid.UUID | None, table: str) -> list[tuple[uuid.UUID, str]]:
    async with await tenant_session(db, org) as session:
        rows = await session.execute(text(f"SELECT organization_id, note FROM {table}"))
        return [(row[0], row[1]) for row in rows]


async def write(db: Database, org: uuid.UUID, note: str, table: str) -> None:
    async with await tenant_session(db, org) as session:
        await session.execute(
            text(f"INSERT INTO {table} (organization_id, note) VALUES (:org, :note)"),
            {"org": org, "note": note},
        )
        await session.commit()


async def test_each_organisation_sees_only_its_own_rows(
    database: Database, probe_table: str
) -> None:
    org_a, org_b = new_org(), new_org()
    await write(database, org_a, "a1", probe_table)
    await write(database, org_a, "a2", probe_table)
    await write(database, org_b, "b1", probe_table)

    rows_a = await visible(database, org_a, probe_table)
    rows_b = await visible(database, org_b, probe_table)

    assert sorted(note for _, note in rows_a) == ["a1", "a2"]
    assert {org for org, _ in rows_a} == {org_a}
    assert rows_b == [(org_b, "b1")]


async def test_no_organisation_context_sees_nothing(database: Database, probe_table: str) -> None:
    await write(database, new_org(), "exists", probe_table)

    assert await visible(database, None, probe_table) == []


async def test_cannot_write_rows_for_another_organisation(
    database: Database, probe_table: str
) -> None:
    org_a, org_b = new_org(), new_org()
    async with await tenant_session(database, org_a) as session:
        with pytest.raises(DBAPIError, match="row-level security"):
            await session.execute(
                text(f"INSERT INTO {probe_table} (organization_id, note) VALUES (:org, 'x')"),
                {"org": org_b},
            )

    assert await visible(database, org_b, probe_table) == []


async def test_cannot_update_or_delete_another_organisations_rows(
    database: Database, probe_table: str
) -> None:
    org_a, org_b = new_org(), new_org()
    await write(database, org_b, "b-original", probe_table)

    async with await tenant_session(database, org_a) as session:
        updated = await session.execute(text(f"UPDATE {probe_table} SET note = 'hijacked'"))
        deleted = await session.execute(text(f"DELETE FROM {probe_table}"))
        await session.commit()

    assert updated.rowcount == 0  # type: ignore[attr-defined]
    assert deleted.rowcount == 0  # type: ignore[attr-defined]
    assert await visible(database, org_b, probe_table) == [(org_b, "b-original")]


async def test_context_is_transaction_local_and_reapplied_to_every_transaction(
    database: Database,
) -> None:
    org = new_org()
    async with await tenant_session(database, org) as session:
        first = (await session.execute(text("SELECT current_setting('app.org_id', true)"))).scalar()
        await session.commit()  # ends transaction 1; SET LOCAL value is discarded
        second = (
            await session.execute(text("SELECT current_setting('app.org_id', true)"))
        ).scalar()
        await session.commit()

    assert first == second == str(org)


async def test_reused_pooled_connection_does_not_keep_previous_organisation(
    single_connection_db: Database, probe_table: str
) -> None:
    org_a = new_org()
    await write(single_connection_db, org_a, "secret-a", probe_table)

    async with await tenant_session(single_connection_db, org_a) as session:
        pid_a = (await session.execute(text("SELECT pg_backend_pid()"))).scalar()
        assert (await session.execute(text(f"SELECT count(*) FROM {probe_table}"))).scalar() == 1

    async with await tenant_session(single_connection_db, None) as session:
        pid_next = (await session.execute(text("SELECT pg_backend_pid()"))).scalar()
        setting = (
            await session.execute(text("SELECT current_setting('app.org_id', true)"))
        ).scalar()
        count = (await session.execute(text(f"SELECT count(*) FROM {probe_table}"))).scalar()

    assert pid_next == pid_a, "test precondition: the same server connection was reused"
    assert setting == ""
    assert count == 0


async def test_setting_is_cleared_on_the_connection_itself_after_commit(
    single_connection_db: Database,
) -> None:
    """SET LOCAL semantics, checked without the session hook: after the tenant transaction ends,
    the raw pooled connection carries no organisation (not merely overwritten by the next hook)."""
    org = new_org()
    async with await tenant_session(single_connection_db, org) as session:
        pid = (await session.execute(text("SELECT pg_backend_pid()"))).scalar()
        await session.commit()

    async with single_connection_db.engine.connect() as connection:  # bypasses TenantSession
        same_pid = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar()
        leftover = (
            await connection.execute(text("SELECT current_setting('app.org_id', true)"))
        ).scalar()

    assert same_pid == pid, "test precondition: the same server connection was reused"
    assert leftover in ("", None)


async def test_setting_is_cleared_on_the_connection_after_rollback(
    single_connection_db: Database,
) -> None:
    org = new_org()
    async with await tenant_session(single_connection_db, org) as session:
        await session.execute(text("SELECT 1"))
        await session.rollback()

    async with single_connection_db.engine.connect() as connection:
        leftover = (
            await connection.execute(text("SELECT current_setting('app.org_id', true)"))
        ).scalar()

    assert leftover in ("", None)


async def test_context_does_not_survive_a_failed_transaction(
    single_connection_db: Database, probe_table: str
) -> None:
    org_a = new_org()
    await write(single_connection_db, org_a, "secret-a", probe_table)

    with pytest.raises(RuntimeError, match="boom"):
        async with await tenant_session(single_connection_db, org_a) as session:
            await session.execute(text(f"SELECT count(*) FROM {probe_table}"))
            raise RuntimeError("boom")

    assert await visible(single_connection_db, None, probe_table) == []


async def test_session_level_setting_left_on_connection_is_overridden(
    single_connection_db: Database, probe_table: str
) -> None:
    """Defence in depth: even if buggy code sets the value for the whole connection (not LOCAL),
    the next session's transaction starts with an explicitly empty organisation."""
    org_a = new_org()
    await write(single_connection_db, org_a, "secret-a", probe_table)
    async with single_connection_db.engine.connect() as connection:
        await connection.execute(text(f"SET app.org_id = '{org_a}'"))  # simulated bug
        await connection.commit()

    assert await visible(single_connection_db, None, probe_table) == []


async def test_concurrent_sessions_never_see_each_others_rows(
    urls: object, probe_table: str
) -> None:
    from tests.integration.conftest import StackUrls

    assert isinstance(urls, StackUrls)
    db = Database(urls.app_db, pool_size=3, max_overflow=0)  # 40 tasks share 3 connections
    orgs = [new_org() for _ in range(8)]
    try:
        for org in orgs:
            await write(db, org, f"note-{org}", probe_table)

        async def probe(org: uuid.UUID) -> set[uuid.UUID]:
            async with await tenant_session(db, org) as session:
                await session.execute(text("SELECT pg_sleep(0.01)"))  # force interleaving
                rows = await session.execute(text(f"SELECT organization_id FROM {probe_table}"))
                return {row[0] for row in rows}

        results = await asyncio.gather(*(probe(orgs[i % len(orgs)]) for i in range(40)))
    finally:
        await db.dispose()

    for i, seen in enumerate(results):
        assert seen == {orgs[i % len(orgs)]}


async def test_session_cannot_switch_organisation_after_commit(
    database: Database, probe_table: str
) -> None:
    """Objects loaded for org A stay cached in the session (expire_on_commit=False); switching the
    same session to org B could serve them without SQL, bypassing RLS. Switching must fail."""
    org_a, org_b = new_org(), new_org()
    await write(database, org_a, "a-row", probe_table)
    async with await tenant_session(database, org_a) as session:
        assert (await session.execute(text(f"SELECT count(*) FROM {probe_table}"))).scalar() == 1
        await session.commit()
        assert not session.in_transaction()
        with pytest.raises(RuntimeError, match="already bound to another organisation"):
            bind_tenant(session, org_b)


async def test_bind_tenant_refuses_to_change_scope_mid_transaction(database: Database) -> None:
    async with database.sessionmaker() as session:
        await session.execute(text("SELECT 1"))
        with pytest.raises(RuntimeError, match="before the session's transaction begins"):
            bind_tenant(session, new_org())
