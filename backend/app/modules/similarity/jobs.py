"""Worker jobs for ticket embeddings (P6-T1): ``embed_ticket`` and the sweeper.

``ctx`` holds what ``app.worker.settings.on_startup`` put there: the app-role ``Database``, the
``EmbedderCache`` and the queue (ARQ's own ``redis``).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.core.logging import get_logger
from app.modules.similarity import service
from app.modules.similarity.queue import enqueue_embedding

logger = get_logger("app.similarity")

# A ticket younger than this is left to its own enqueue. One sweep queues at most SWEEP_LIMIT
# tickets, newest first; there is no age limit, so older tickets are backfilled a batch a minute.
SWEEP_SETTLE = timedelta(minutes=2)
SWEEP_LIMIT = 200


def _now() -> datetime:
    return datetime.now(UTC)


async def embed_ticket(ctx: dict[str, Any], organization_id: str, ticket_id: str) -> str:
    return await service.embed_ticket(
        ctx["db"].sessionmaker, ctx["embedder"], uuid.UUID(organization_id), uuid.UUID(ticket_id)
    )


async def sweep_unembedded(ctx: dict[str, Any]) -> int:
    """Queue tickets with no embedding from the active model. Returns how many were queued."""
    # The SECURITY DEFINER lookup returns only (organisation id, ticket id) pairs; each job binds
    # its organisation and reads the ticket under RLS. No organisation is bound here.
    async with ctx["db"].sessionmaker() as session, session.begin():
        rows = (
            await session.execute(
                text("SELECT organization_id, ticket_id FROM ai_unembedded_tickets(:b, :n)"),
                {"b": _now() - SWEEP_SETTLE, "n": SWEEP_LIMIT},
            )
        ).all()
    queued = 0
    for organization_id, ticket_id in rows:
        queued += await enqueue_embedding(ctx["redis"], organization_id, ticket_id)
    if rows:
        logger.info("embedding_sweep", found=len(rows), queued=queued)
    return queued
