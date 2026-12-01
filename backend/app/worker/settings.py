"""Background worker (ARQ) configuration.

Run:  ``arq app.worker.settings.WorkerSettings``
Health check (used by Docker):  ``arq --check app.worker.settings.WorkerSettings``

Real jobs (ticket analysis, KB indexing, imports, SLA sweeps) are registered here in later tasks.
For now the worker only has ``ping``, a diagnostic job used to verify the queue end to end
(API container enqueues → Redis → worker executes → result returned).
"""

from typing import Any, ClassVar

from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger

logger = get_logger("app.worker")


async def ping(_ctx: dict[str, Any]) -> str:
    """Diagnostic job: proves a job can travel through the queue and back."""
    return "pong"


async def on_startup(_ctx: dict[str, Any]) -> None:
    configure_logging(get_settings())
    logger.info("worker_started")


async def on_shutdown(_ctx: dict[str, Any]) -> None:
    logger.info("worker_stopped")


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ping]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = redis_settings()
    # The worker writes a heartbeat key at this interval; `arq --check` reads it.
    health_check_interval = 10
    max_tries = 3
