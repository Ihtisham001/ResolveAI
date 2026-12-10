"""Background worker (ARQ) configuration.

Run:  ``arq app.worker.settings.WorkerSettings``
Health check (used by Docker):  ``arq --check app.worker.settings.WorkerSettings``

Jobs:

* ``ping``: diagnostic, proves a job can travel through the queue and back.
* ``analyse_ticket`` (P5-T8): classify a ticket and score its sentiment with the registry's active
  models, store a ``ticket_ai_analyses`` row (app/modules/ai_triage).
* ``sweep_unanalysed`` (cron, every minute): re-queue recent tickets with no analysis, so a ticket
  whose enqueue was lost (Redis or the worker down) is still analysed.
* ``embed_ticket`` (P6-T1): embed a ticket's text with the registry's active embedder and store it
  in ``ticket_embeddings`` (app/modules/similarity).
* ``sweep_unembedded`` (cron, every minute at :30): queue tickets with no embedding from the active
  embedder: lost enqueues, older tickets (backfill) and a newly activated model.
* ``index_article`` (P7-T2): chunk, embed and store a published article for search, or remove the
  chunks of an unpublished one (app/modules/knowledge).
* ``sweep_unindexed`` (cron, every minute at :45): queue articles whose index is out of date.
* ``sweep_sla`` (cron, every minute at :15): record SLA at-risk and breach alerts (events and
  notifications) that are due (app/modules/sla, P9-T2).
* ``process_import`` (P11): an import's dry run or import (app/modules/imports).
* ``sweep_imports`` (cron, every minute at :50): queue import jobs again that stalled (a lost
  enqueue or a worker restart).
* ``run_insights`` (cron, nightly at 02:30 UTC): rebuild each organisation's daily ticket metrics
  and store the insights the statistical detectors find (app/modules/insights, P10).

The worker connects as the app role (RLS applies), like the API.
"""

from typing import Any, ClassVar

from arq import cron, func
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.database import Database
from app.core.logging import configure_logging, get_logger
from app.modules.ai_triage.jobs import analyse_ticket, sweep_unanalysed
from app.modules.ai_triage.service import ModelCache
from app.modules.imports.jobs import process_import, sweep_imports
from app.modules.insights.pipeline import run_insights
from app.modules.knowledge.jobs import index_article, sweep_unindexed
from app.modules.similarity.jobs import embed_ticket, sweep_unembedded
from app.modules.similarity.service import EmbedderCache
from app.modules.sla.jobs import sweep_sla

logger = get_logger("app.worker")


async def ping(_ctx: dict[str, Any]) -> str:
    """Diagnostic job: proves a job can travel through the queue and back."""
    return "pong"


async def on_startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings)
    ctx["db"] = Database.from_settings(settings)
    if ctx["db"] is None:
        raise RuntimeError("RESOLVEAI_DATABASE_URL is not set; the worker needs the database")
    ctx["models"] = ModelCache()
    ctx["embedder"] = EmbedderCache()
    logger.info("worker_started")


async def on_shutdown(ctx: dict[str, Any]) -> None:
    if ctx.get("db") is not None:
        await ctx["db"].dispose()
    logger.info("worker_stopped")


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        ping,
        # No kept result: the job id (one per ticket) can be queued again as soon as it finishes.
        func(analyse_ticket, keep_result=0, timeout=60),
        func(embed_ticket, keep_result=0, timeout=60),
        func(index_article, keep_result=0, timeout=120),
        # Up to 100,000 rows in one transaction; no retry: a stalled job is swept (P11).
        func(process_import, keep_result=0, timeout=1800, max_tries=1),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_unanalysed, second=0, run_at_startup=False, unique=True, timeout=60),
        cron(sweep_unembedded, second=30, run_at_startup=False, unique=True, timeout=60),
        cron(sweep_unindexed, second=45, run_at_startup=False, unique=True, timeout=60),
        cron(sweep_sla, second=15, run_at_startup=False, unique=True, timeout=60),
        cron(sweep_imports, second=50, run_at_startup=False, unique=True, timeout=60),
        cron(
            run_insights,
            hour=2,
            minute=30,
            second=0,
            run_at_startup=False,
            unique=True,
            timeout=900,
        ),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = redis_settings()
    # The worker writes a heartbeat key at this interval; `arq --check` reads it.
    health_check_interval = 10
    max_tries = 3
