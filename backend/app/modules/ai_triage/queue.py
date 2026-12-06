"""Enqueueing ticket analyses (P5-T8).

The API enqueues after its transaction has committed (a FastAPI background task runs after the
response, and the request session commits before the response), so no job refers to a rolled
back ticket. Enqueueing never fails a request: if Redis is down the error is logged, and the
worker's sweeper finds the ticket later because it has no analysis row.

The job id is derived from the ticket, so a ticket is queued at most once at a time; results are
not kept, so a later re-enqueue (sweeper, manual re-analysis) is accepted once the job is done.
"""

import uuid

from arq.connections import ArqRedis

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger("app.ai_triage")

JOB = "analyse_ticket"


def job_id(ticket_id: uuid.UUID) -> str:
    return f"{JOB}:{ticket_id}"


def create_queue(settings: Settings) -> ArqRedis:
    """A client for the job queue; it connects on first use, so startup never waits on Redis."""
    queue: ArqRedis = ArqRedis.from_url(
        settings.redis_url,
        socket_connect_timeout=settings.readiness_timeout_seconds,
        socket_timeout=settings.readiness_timeout_seconds,
    )
    return queue


async def enqueue_analysis(
    queue: ArqRedis | None, organization_id: uuid.UUID, ticket_id: uuid.UUID, *, reason: str
) -> bool:
    """True if a job was queued (False: already queued, no queue, or Redis unavailable)."""
    if queue is None:
        return False
    try:
        job = await queue.enqueue_job(
            JOB, str(organization_id), str(ticket_id), reason, _job_id=job_id(ticket_id)
        )
    except Exception as error:  # Redis down or slow: the sweeper recovers the ticket
        logger.warning("ai_enqueue_failed", ticket_id=str(ticket_id), error=type(error).__name__)
        return False
    return job is not None
