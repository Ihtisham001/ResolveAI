"""Inline job backend (P13, lite profile): the worker's jobs run inside the API process.

Free hosts offer no background worker and no free Redis that survives a polling worker, so the
hosted demo sets ``RESOLVEAI_JOB_BACKEND=inline``. :class:`InlineQueue` then takes the place of
the ARQ client (``app.state.queue``) and of ``ctx["redis"]`` in jobs: it has the same
``enqueue_job(name, *args, _job_id=...)`` signature, so request handlers and jobs enqueue
exactly as they do with Redis. The functions, their timeouts and the cron jobs come from
:class:`app.worker.settings.WorkerSettings`, so both backends always run the same set.

Semantics, kept close to ARQ's: a job id that is queued or running is not queued again (returns
None); at most ``inline_job_concurrency`` jobs run at once; each has its function's timeout; a
failure is logged, never raised into the request. There are no retries and nothing survives a
restart: the scheduled sweeps (``POST /internal/cron/{job}``) find unprocessed work again, as they
do after a lost Redis enqueue.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.core.logging import get_logger

logger = get_logger("app.worker.inline")

JobFunction = Callable[..., Awaitable[Any]]
ARQ_DEFAULT_TIMEOUT_S = 300.0


@dataclass(frozen=True)
class JobSpec:
    name: str
    coroutine: JobFunction
    timeout_s: float | None


@dataclass(frozen=True)
class InlineJob:
    job_id: str


def _spec(entry: Any, name: str | None = None) -> JobSpec:
    """An ARQ ``func``/``cron`` entry (or a plain coroutine function) as a JobSpec."""
    coroutine = getattr(entry, "coroutine", entry)
    # ARQ's own default (job_timeout) when an entry sets none.
    timeout = getattr(entry, "timeout_s", None) or ARQ_DEFAULT_TIMEOUT_S
    return JobSpec(
        name=name or getattr(entry, "name", coroutine.__name__),
        coroutine=coroutine,
        timeout_s=timeout,
    )


def worker_jobs() -> tuple[dict[str, JobSpec], dict[str, JobSpec]]:
    """(functions by name, cron jobs by their function's name) of the real worker."""
    from app.worker.settings import WorkerSettings

    functions = {spec.name: spec for spec in map(_spec, WorkerSettings.functions)}
    crons = {}
    for entry in WorkerSettings.cron_jobs:
        spec = _spec(entry, name=entry.coroutine.__name__)
        crons[spec.name] = spec
    return functions, crons


class InlineQueue:
    def __init__(
        self,
        functions: dict[str, JobSpec],
        crons: dict[str, JobSpec],
        ctx: dict[str, Any],
        *,
        concurrency: int,
    ) -> None:
        self.functions = functions
        self.crons = crons
        self.ctx = ctx
        # Jobs enqueue further jobs through ctx["redis"], as under ARQ.
        self.ctx["redis"] = self
        self._limit = asyncio.Semaphore(concurrency)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._closed = False

    async def enqueue_job(
        self, function: str, *args: Any, _job_id: str | None = None, **kwargs: Any
    ) -> InlineJob | None:
        spec = self.functions.get(function)
        if spec is None:
            raise ValueError(f"unknown job {function!r}")
        return self._start(spec, args, kwargs, _job_id or uuid.uuid4().hex)

    def run_cron(self, name: str) -> InlineJob | None:
        """Start a scheduled job now (None: unknown, or the same one is still running)."""
        spec = self.crons.get(name)
        if spec is None:
            return None
        return self._start(spec, (), {}, f"cron:{name}")

    def _start(
        self, spec: JobSpec, args: tuple[Any, ...], kwargs: dict[str, Any], job_id: str
    ) -> InlineJob | None:
        if self._closed or job_id in self._tasks:
            return None
        task = asyncio.create_task(self._run(spec, args, kwargs, job_id), name=job_id)
        self._tasks[job_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job_id, None))
        return InlineJob(job_id)

    async def _run(
        self, spec: JobSpec, args: tuple[Any, ...], kwargs: dict[str, Any], job_id: str
    ) -> None:
        async with self._limit:
            try:
                async with asyncio.timeout(spec.timeout_s):
                    await spec.coroutine(self.ctx, *args, **kwargs)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # a job never fails a request or the process
                logger.error("inline_job_failed", job_id=job_id, error=type(error).__name__)

    @property
    def running(self) -> list[str]:
        return sorted(self._tasks)

    async def drain(self) -> None:
        """Wait for every queued or running job (tests, and a graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    async def aclose(self) -> None:
        self._closed = True
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)
