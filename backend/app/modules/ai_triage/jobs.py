"""Worker jobs for ticket analysis (P5-T8): ``analyse_ticket`` and the sweeper.

``ctx`` (ARQ's job context) holds what ``app.worker.settings.on_startup`` put there: the app-role
``Database``, the ``ModelCache`` and the queue (ARQ's own ``redis``).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.core.logging import get_logger
from app.modules.ai_triage import service
from app.modules.ai_triage.models import REASONS
from app.modules.ai_triage.queue import enqueue_analysis

logger = get_logger("app.ai_triage")

# A ticket younger than this is left to its own enqueue; older than the window it is not swept
# (re-analyse it by hand). One sweep queues at most SWEEP_LIMIT tickets.
SWEEP_SETTLE = timedelta(minutes=2)
SWEEP_WINDOW = timedelta(days=7)
SWEEP_LIMIT = 200


def _now() -> datetime:
    return datetime.now(UTC)


async def analyse_ticket(
    ctx: dict[str, Any], organization_id: str, ticket_id: str, reason: str = "created"
) -> str:
    if reason not in REASONS:
        raise ValueError(f"unknown analysis reason {reason!r}")
    outcome = await service.analyse_ticket(
        ctx["db"].sessionmaker,
        ctx["models"],
        uuid.UUID(organization_id),
        uuid.UUID(ticket_id),
        reason=reason,
        clock=_now,
    )
    return outcome.result


async def sweep_unanalysed(ctx: dict[str, Any]) -> int:
    """Queue recent tickets that have no analysis (their enqueue was lost). Returns how many."""
    now = _now()
    # The SECURITY DEFINER lookup returns only (organisation id, ticket id) pairs; each job binds
    # its organisation and reads the ticket under RLS. No organisation is bound here.
    async with ctx["db"].sessionmaker() as session, session.begin():
        rows = (
            await session.execute(
                text("SELECT organization_id, ticket_id FROM ai_unanalysed_tickets(:b, :a, :n)"),
                {"b": now - SWEEP_SETTLE, "a": now - SWEEP_WINDOW, "n": SWEEP_LIMIT},
            )
        ).all()
    queued = 0
    for organization_id, ticket_id in rows:
        queued += await enqueue_analysis(ctx["redis"], organization_id, ticket_id, reason="sweep")
    if rows:
        logger.info("ai_sweep", found=len(rows), queued=queued)
    return queued
