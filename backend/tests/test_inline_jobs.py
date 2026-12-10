"""Inline job backend and the cron endpoint (P13, lite profile)."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.worker.inline import InlineQueue, JobSpec, worker_jobs
from app.worker.settings import WorkerSettings

SECRET = "s" * 40


def test_inline_runs_exactly_the_workers_jobs() -> None:
    functions, crons = worker_jobs()
    assert set(functions) == {
        getattr(f, "name", getattr(f, "__name__", "")) for f in WorkerSettings.functions
    }
    assert set(crons) == {job.coroutine.__name__ for job in WorkerSettings.cron_jobs}
    # Timeouts carry over (the arq default of 300 s where none is set).
    assert all(spec.timeout_s is not None for spec in functions.values())


def _queue(**jobs: Callable[..., Any]) -> InlineQueue:
    specs = {name: JobSpec(name, fn, 1.0) for name, fn in jobs.items()}
    return InlineQueue(
        specs,
        {"tick": JobSpec("tick", jobs["tick"], 1.0)} if "tick" in jobs else {},
        {},
        concurrency=1,
    )


@pytest.mark.anyio
async def test_a_queued_job_id_is_not_queued_twice_and_jobs_chain() -> None:
    seen: list[tuple[str, str]] = []
    gate = asyncio.Event()

    async def first(ctx: dict[str, Any], value: str) -> None:
        await gate.wait()
        seen.append(("first", value))
        # Jobs enqueue through ctx["redis"], as under ARQ.
        await ctx["redis"].enqueue_job("second", value, _job_id="second:1")

    async def second(_ctx: dict[str, Any], value: str) -> None:
        seen.append(("second", value))

    queue = _queue(first=first, second=second)
    assert await queue.enqueue_job("first", "a", _job_id="first:1") is not None
    assert await queue.enqueue_job("first", "a", _job_id="first:1") is None  # still queued
    gate.set()
    await queue.drain()
    assert seen == [("first", "a"), ("second", "a")]
    assert queue.running == []
    # Finished: the same id can be queued again.
    assert await queue.enqueue_job("second", "b", _job_id="second:1") is not None
    await queue.drain()
    with pytest.raises(ValueError, match="unknown job"):
        await queue.enqueue_job("nope")


@pytest.mark.anyio
async def test_failures_and_timeouts_are_logged_not_raised_and_close_cancels() -> None:
    async def boom(_ctx: dict[str, Any]) -> None:
        raise RuntimeError("bad")

    async def slow(_ctx: dict[str, Any]) -> None:
        await asyncio.sleep(5)

    queue = _queue(boom=boom, slow=slow)
    await queue.enqueue_job("boom")
    await queue.enqueue_job("slow")  # timeout 1 s
    await queue.drain()
    assert queue.running == []

    await queue.enqueue_job("slow")
    await queue.aclose()
    assert queue.running == []
    assert await queue.enqueue_job("slow") is None  # closed


def _inline_client(client_factory: Callable[..., TestClient], **overrides: Any) -> TestClient:
    return client_factory(job_backend="inline", **overrides)


def test_cron_endpoint_is_404_unless_inline_with_secret_and_right_name(
    client_factory: Callable[..., TestClient],
) -> None:
    path = "/internal/cron/sweep_sla"
    good = {"X-Cron-Secret": SECRET}
    with client_factory(cron_secret=SECRET) as arq_client:  # arq backend: no such endpoint
        assert arq_client.post(path, headers=good).status_code == 404
    with _inline_client(client_factory) as no_secret:
        assert no_secret.post(path, headers=good).status_code == 404
    with _inline_client(client_factory, cron_secret=SECRET) as client:
        assert client.post(path).status_code == 404
        assert client.post(path, headers={"X-Cron-Secret": SECRET[:-1] + "x"}).status_code == 404
        assert client.post("/internal/cron/ping", headers=good).status_code == 404  # not a cron
        assert client.get(path, headers=good).status_code == 405
        response = client.post("/internal/cron/run_insights", headers=good)
        assert response.status_code == 202
        assert response.json()["job"] == "run_insights"


def test_cron_secret_must_be_long(client_factory: Callable[..., TestClient]) -> None:
    with pytest.raises(ValueError, match="at least 32 bytes"):
        client_factory(cron_secret="short")


def test_inline_readiness_needs_only_the_database(
    client_factory: Callable[..., TestClient],
) -> None:
    with _inline_client(client_factory) as client:
        body = client.get("/health/ready").json()
    assert set(body["checks"]) == {"database"}
