"""Demo data seeding (P8-T0): replayed through the ticket service, deterministic, clearly marked.

Two seeds with the same parameters into two organisations must give the same history; the
history must be what the app itself would have written (events in time order, denormalised times
consistent with them) and stay inside the demo organisation.
"""

import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from app.core.database import Database
from app.core.ids import uuid7
from app.core.tenancy import TenantContext
from app.modules.analytics import demo_seed
from app.modules.analytics.demo_seed import DEMO_DOMAIN, World, seed
from app.modules.analytics.metrics import AnalyticsQueries, Period
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

END = datetime(2026, 6, 1, tzinfo=UTC)
DAYS, TICKETS = 30, 40
BACKEND = Path(__file__).resolve().parents[2]


async def _seed(database: Database, slug: str) -> World | None:
    return await seed(
        database,
        auth_settings(),
        slug=slug,
        tickets=TICKETS,
        days=DAYS,
        seed_value=11,
        end=END,
        password=secrets.token_urlsafe(16),
    )


async def test_seed_is_deterministic_marked_and_consistent(
    database: Database, urls: StackUrls, migrated: None
) -> None:
    slug_a, slug_b = (f"demo-{secrets.token_hex(4)}" for _ in range(2))
    world_a, world_b = await _seed(database, slug_a), await _seed(database, slug_b)
    assert world_a is not None and world_b is not None
    assert world_a.counts == world_b.counts
    assert sum(world_a.counts.values()) == TICKETS
    assert await _seed(database, slug_a) is None  # an existing slug changes nothing

    period = Period(END - timedelta(days=DAYS), END)
    summaries = []
    for world in (world_a, world_b):
        org = world.org_id
        context = TenantContext(org, uuid7(), "admin", uuid7(), 1, frozenset())
        async with database.sessionmaker() as session:
            summary = await AnalyticsQueries(session, context).summary(period)
        summaries.append(summary)
    assert summaries[0] == summaries[1]
    assert summaries[0].total_tickets == TICKETS
    assert summaries[0].resolved_tickets > 0 and summaries[0].csat.responses > 0
    # P9-T1: every ticket got due times from its priority's demo policy.
    sla = summaries[0].sla
    assert sla.available and sla.first_response and sla.first_response.denominator > 0

    org = world_a.org_id
    with as_app(urls, org) as conn:
        name, settings = conn.execute(
            "SELECT name, settings FROM organizations WHERE id = %s", (org,)
        ).fetchone()  # type: ignore[misc]
        assert name.endswith("(demo)") and settings["demo_data"] is True
        emails = [row[0] for row in conn.execute("SELECT email FROM users").fetchall()]
        emails += [row[0] for row in conn.execute("SELECT email FROM customers").fetchall()]
        assert emails and all(email.endswith(DEMO_DOMAIN) for email in emails)
        # Everything happened inside the simulated period, in order.
        bad = conn.execute(
            "SELECT count(*) FROM tickets t WHERE t.created_at < %s OR t.created_at >= %s "
            "OR t.first_response_at < t.created_at OR t.first_resolved_at < t.created_at "
            "OR t.first_resolved_at >= %s",
            (period.start, period.end, period.end),
        ).fetchone()
        assert bad == (0,)
        wrong_due = conn.execute(
            "SELECT count(*) FROM tickets t JOIN sla_policies p ON p.id = t.sla_policy_id "
            "WHERE t.priority <> p.priority OR t.first_response_due_at <> t.created_at "
            "+ make_interval(mins => p.first_response_minutes) OR t.resolution_due_at <> "
            "t.created_at + make_interval(mins => p.resolution_minutes)"
        ).fetchone()
        unmatched = conn.execute("SELECT count(*) FROM tickets WHERE sla_policy_id IS NULL")
        assert wrong_due == (0,) and unmatched.fetchone() == (0,)
        out_of_order = conn.execute(
            "SELECT count(*) FROM ticket_events e JOIN tickets t ON t.id = e.ticket_id "
            "WHERE e.created_at < t.created_at OR e.created_at >= %s",
            (period.end,),
        ).fetchone()
        assert out_of_order == (0,)
        # Denormalised times agree with the events the service wrote.
        mismatched = conn.execute(
            "SELECT count(*) FROM tickets t WHERE t.first_resolved_at IS DISTINCT FROM ("
            "SELECT min(e.created_at) FROM ticket_events e WHERE e.ticket_id = t.id "
            "AND e.event_type = 'status_changed' AND e.to_value->>'status' = 'resolved')"
        ).fetchone()
        assert mismatched == (0,)
        unread = conn.execute("SELECT count(*) FROM notifications WHERE read_at IS NULL").fetchone()
        assert unread == (0,)


async def test_a_failed_seed_writes_nothing_and_the_slug_can_be_seeded_again(
    database: Database, urls: StackUrls, migrated: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    slug = f"demo-{secrets.token_hex(4)}"
    real_replay = demo_seed.replay_ticket
    calls = 0

    async def failing_replay(*args: Any, **kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("simulated failure part-way through the seed")
        return await real_replay(*args, **kwargs)

    monkeypatch.setattr(demo_seed, "replay_ticket", failing_replay)
    with pytest.raises(RuntimeError, match="simulated failure"):
        await _seed(database, slug)
    monkeypatch.setattr(demo_seed, "replay_ticket", real_replay)

    # Nothing of the failed run is left: the organisation (unique slug) and its users were
    # rolled back with the tickets, so the same slug seeds in full.
    world = await _seed(database, slug)
    assert world is not None
    assert sum(world.counts.values()) == TICKETS
    with as_app(urls, world.org_id) as conn:
        users = conn.execute("SELECT count(*) FROM users").fetchone()
        assert users == (len(demo_seed.STAFF) + len(world.customers),)


async def test_the_documented_command_seeds_and_reports_an_existing_slug(
    urls: StackUrls, migrated: None
) -> None:
    """``python -m app.modules.analytics.demo_seed`` in a fresh interpreter: only the modules it
    imports itself are loaded, so every model the ticket service touches must be registered."""
    slug = f"demo-{secrets.token_hex(4)}"
    command = [sys.executable, "-m", "app.modules.analytics.demo_seed", "--slug", slug,
               "--tickets", "3", "--days", "7", "--end", "2026-06-01T00:00Z"]  # fmt: skip
    env = {
        **os.environ,
        "RESOLVEAI_DATABASE_URL": urls.app_db,
        "RESOLVEAI_DEMO_PASSWORD": secrets.token_urlsafe(16),
    }
    first = await anyio.run_process(command, cwd=BACKEND, env=env, check=False)
    assert first.returncode == 0, first.stderr.decode()[-2000:]
    assert f"demo organisation {slug!r}" in first.stdout.decode()
    again = await anyio.run_process(command, cwd=BACKEND, env=env, check=False)
    assert again.returncode == 0, again.stderr.decode()[-2000:]
    assert f"organisation {slug!r} already exists; nothing changed" in again.stdout.decode()
