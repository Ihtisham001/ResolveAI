"""Worker jobs for the knowledge base index (P7-T2): ``index_article`` and the sweeper.

``ctx`` holds what ``app.worker.settings.on_startup`` put there: the app-role ``Database``, the
``EmbedderCache`` and the queue (ARQ's own ``redis``).
"""

import uuid
from typing import Any

from sqlalchemy import text

from app.core.logging import get_logger
from app.modules.knowledge import indexing
from app.modules.knowledge.queue import enqueue_indexing

logger = get_logger("app.knowledge")

SWEEP_LIMIT = 100


async def index_article(ctx: dict[str, Any], organization_id: str, article_id: str) -> str:
    return await indexing.index_article(
        ctx["db"].sessionmaker, ctx["embedder"], uuid.UUID(organization_id), uuid.UUID(article_id)
    )


async def sweep_unindexed(ctx: dict[str, Any]) -> int:
    """Queue articles whose index is out of date. Returns how many were queued."""
    # The SECURITY DEFINER lookup returns only (organisation id, article id) pairs; each job binds
    # its organisation and reads the article under RLS. No organisation is bound here.
    async with ctx["db"].sessionmaker() as session, session.begin():
        rows = (
            await session.execute(
                text("SELECT organization_id, article_id FROM kb_articles_to_index(:n)"),
                {"n": SWEEP_LIMIT},
            )
        ).all()
    queued = 0
    for organization_id, article_id in rows:
        queued += await enqueue_indexing(ctx["redis"], organization_id, article_id)
    if rows:
        logger.info("indexing_sweep", found=len(rows), queued=queued)
    return queued
