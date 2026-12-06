"""Enqueueing article indexing (P7-T2), like ``similarity.queue``.

Enqueued after the change has committed; never fails a request. If Redis is down the sweeper
finds the article later (no chunks for its current version, or chunks while unpublished).
"""

import uuid

from arq.connections import ArqRedis

from app.core.logging import get_logger

logger = get_logger("app.knowledge")

JOB = "index_article"


def job_id(article_id: uuid.UUID) -> str:
    return f"{JOB}:{article_id}"


async def enqueue_indexing(
    queue: ArqRedis | None, organization_id: uuid.UUID, article_id: uuid.UUID
) -> bool:
    """True if a job was queued (False: already queued, no queue, or Redis unavailable)."""
    if queue is None:
        return False
    try:
        job = await queue.enqueue_job(
            JOB, str(organization_id), str(article_id), _job_id=job_id(article_id)
        )
    except Exception as error:  # Redis down or slow: the sweeper recovers the article
        logger.warning(
            "indexing_enqueue_failed", article_id=str(article_id), error=type(error).__name__
        )
        return False
    return job is not None
