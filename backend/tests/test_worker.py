"""Unit tests for the worker configuration (no Redis needed).

The real enqueue → Redis → worker round trip is verified against the running stack by
infra/scripts/check-stack.sh.
"""

import asyncio

import pytest

from app.core.config import get_settings
from app.worker import settings as worker_settings


def test_ping_job_returns_pong() -> None:
    assert asyncio.run(worker_settings.ping({})) == "pong"


def test_worker_registers_its_jobs_and_health_check() -> None:
    names = {
        getattr(fn, "name", None) or getattr(fn, "__name__", "")
        for fn in worker_settings.WorkerSettings.functions
    }

    assert names == {"ping", "analyse_ticket", "embed_ticket", "index_article", "process_import"}
    assert [job.name for job in worker_settings.WorkerSettings.cron_jobs] == [
        "cron:sweep_unanalysed",
        "cron:sweep_unembedded",
        "cron:sweep_unindexed",
        "cron:sweep_sla",
        "cron:sweep_imports",
        "cron:run_insights",
    ]
    assert worker_settings.WorkerSettings.health_check_interval > 0


def test_redis_settings_follow_configured_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESOLVEAI_REDIS_URL", "redis://queue-host:6390/2")
    get_settings.cache_clear()
    try:
        redis = worker_settings.redis_settings()
    finally:
        get_settings.cache_clear()

    assert (redis.host, redis.port, redis.database) == ("queue-host", 6390, 2)
