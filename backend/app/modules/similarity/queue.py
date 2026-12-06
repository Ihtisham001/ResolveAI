"""Enqueueing ticket embeddings (P6-T1), like ``ai_triage.queue``.

Enqueued after the ticket's transaction has committed; never fails a request. If Redis is down the
sweeper finds the ticket later because it has no embedding from the active model. One job id per
ticket, results not kept.
"""

import uuid

from arq.connections import ArqRedis

from app.core.logging import get_logger

logger = get_logger("app.similarity")

JOB = "embed_ticket"


def job_id(ticket_id: uuid.UUID) -> str:
    return f"{JOB}:{ticket_id}"


async def enqueue_embedding(
    queue: ArqRedis | None, organization_id: uuid.UUID, ticket_id: uuid.UUID
) -> bool:
    """True if a job was queued (False: already queued, no queue, or Redis unavailable)."""
    if queue is None:
        return False
    try:
        job = await queue.enqueue_job(
            JOB, str(organization_id), str(ticket_id), _job_id=job_id(ticket_id)
        )
    except Exception as error:  # Redis down or slow: the sweeper recovers the ticket
        logger.warning(
            "embedding_enqueue_failed", ticket_id=str(ticket_id), error=type(error).__name__
        )
        return False
    return job is not None
