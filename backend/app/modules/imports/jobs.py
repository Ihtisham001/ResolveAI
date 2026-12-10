"""Worker jobs for imports (P11-T2, P11-T3; FR-10.6): ``process_import`` and its sweeper.

The API commits a job's ``validating`` or ``importing`` status, then queues ``process_import``
(job id ``process_import:<job id>``, so one job is never queued twice). ``sweep_imports`` (cron,
every minute) queues again the jobs in those states that have not moved for ``STALL_AFTER``: a
lost enqueue, or a worker that stopped mid-run (the import rolled back with it, so running it
again from the start is safe).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from arq.connections import ArqRedis
from sqlalchemy import text

from app.core.logging import get_logger
from app.modules.ai_triage.queue import enqueue_analysis
from app.modules.imports import pipeline
from app.modules.imports.models import FAILED, IMPORTING, VALIDATING

logger = get_logger(__name__)

JOB: Final = "process_import"
STALL_AFTER: Final = timedelta(minutes=3)
SWEEP_LIMIT: Final = 20


def job_id(import_job_id: uuid.UUID) -> str:
    return f"{JOB}:{import_job_id}"


def _now() -> datetime:
    return datetime.now(UTC)


async def enqueue_import(
    queue: ArqRedis | None, organization_id: uuid.UUID, import_job_id: uuid.UUID
) -> bool:
    """True if queued now. Never raises: the sweeper queues the job later if this fails."""
    if queue is None:
        return False
    try:
        job = await queue.enqueue_job(
            JOB, str(organization_id), str(import_job_id), _job_id=job_id(import_job_id)
        )
    except Exception as error:  # Redis down or slow
        logger.warning("import_enqueue_failed", import_job_id=str(import_job_id),
                       error=type(error).__name__)  # fmt: skip
        return False
    return job is not None


async def process_import(ctx: dict[str, Any], organization_id: str, import_job_id: str) -> str:
    org = uuid.UUID(organization_id)
    job = uuid.UUID(import_job_id)
    sessionmaker = ctx["db"].sessionmaker
    status = await pipeline.current_status(sessionmaker, org, job)
    try:
        if status == VALIDATING:
            outcome = await pipeline.validate(sessionmaker, org, job, clock=_now)
        elif status == IMPORTING:
            result = await pipeline.run_import(sessionmaker, org, job, clock=_now)
            outcome = result.status
            if result.ticket_ids and await pipeline.wants_analysis(sessionmaker, org, job):
                queue: ArqRedis = ctx["redis"]
                for ticket_id in result.ticket_ids:
                    await enqueue_analysis(queue, org, ticket_id, reason="import")
        else:
            return f"skipped:{status}"
    except Exception:
        logger.exception("import_failed", import_job_id=import_job_id)
        if status is not None:
            await pipeline.fail(sessionmaker, org, job, status, pipeline.GENERIC_FAILURE)
        return FAILED
    logger.info("import_processed", import_job_id=import_job_id, outcome=outcome)
    return outcome


async def sweep_imports(ctx: dict[str, Any]) -> int:
    """Queue stalled import jobs again; returns how many were queued."""
    async with ctx["db"].sessionmaker() as session:
        rows = (
            await session.execute(
                text("SELECT organization_id, import_job_id FROM stalled_import_jobs(:b, :n)"),
                {"b": _now() - STALL_AFTER, "n": SWEEP_LIMIT},
            )
        ).all()
    queued = 0
    for organization_id, import_job_id in rows:
        if await enqueue_import(ctx.get("redis"), organization_id, import_job_id):
            queued += 1
    if queued:
        logger.info("imports_requeued", count=queued)
    return queued
