"""Scheduled jobs over HTTP for the lite profile (P13, DEPLOYMENT_STRATEGY.md §3).

With ``RESOLVEAI_JOB_BACKEND=inline`` there is no worker to run the cron schedule, so GitHub
Actions calls ``POST /internal/cron/{job}`` (``sweep_sla``, ``run_insights``, ...) with the shared
secret in ``X-Cron-Secret``. The job starts in the API process and the call returns 202 at once;
a job that is still running is not started twice.

The route exists only when the inline backend and ``RESOLVEAI_CRON_SECRET`` are both set; any
other call, a wrong secret or an unknown job name all answer the same 404, so the endpoint
reveals nothing. It touches no organisation's data itself: the jobs use the ids-only SECURITY
DEFINER lookups and bind each organisation, exactly as in the worker.
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError
from app.core.logging import get_logger

router = APIRouter(tags=["internal"])
logger = get_logger("app.worker.cron")


@router.post(
    "/internal/cron/{job}",
    status_code=202,
    summary="Start a scheduled job (lite profile; X-Cron-Secret; 404 when disabled)",
    responses={404: {"description": "Disabled, wrong secret or unknown job"}},
)
async def run_cron(
    job: str,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    secret: Annotated[str | None, Header(alias="X-Cron-Secret")] = None,
) -> JSONResponse:
    expected = settings.cron_secret
    queue = getattr(request.app.state, "queue", None)
    if (
        settings.job_backend != "inline"
        or expected is None
        or secret is None
        or not hmac.compare_digest(secret.encode(), expected.get_secret_value().encode())
        or queue is None
        or job not in queue.crons
    ):
        raise NotFoundError()
    started = queue.run_cron(job) is not None
    logger.info("cron_requested", job=job, started=started)
    return JSONResponse({"job": job, "started": started}, status_code=202)
