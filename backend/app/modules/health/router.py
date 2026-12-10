"""Health endpoints.

* ``GET /health``: **liveness**. The process is up and serving requests. Checks nothing else, so a
  hosting platform does not restart the API just because the database is briefly unreachable.
* ``GET /health/ready``: **readiness**. Actually queries the database (``SELECT 1``) and pings
  Redis, each with a timeout. Returns 200 only if every dependency answered, otherwise 503. Failure
  responses contain no connection details; the reason is logged server-side.
"""

import asyncio
import time
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.database import Database
from app.core.logging import get_logger

router = APIRouter(tags=["health"])
logger = get_logger("app.health")

CheckStatus = Literal["ok", "unavailable", "not_configured"]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    environment: str


class DependencyCheck(BaseModel):
    status: CheckStatus
    latency_ms: float | None = None


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, DependencyCheck]


@router.get("/health", response_model=HealthResponse, summary="Liveness check")
async def health(settings: Settings = Depends(get_settings)) -> HealthResponse:  # noqa: B008
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment.value,
    )


async def _check_database(database: Database | None, timeout_seconds: float) -> DependencyCheck:
    if database is None:
        return DependencyCheck(status="not_configured")
    start = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_seconds), database.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("readiness_check_failed", dependency="database", error=type(exc).__name__)
        return DependencyCheck(status="unavailable")
    return DependencyCheck(status="ok", latency_ms=round((time.perf_counter() - start) * 1000, 2))


async def _check_redis(redis: Redis | None, timeout_seconds: float) -> DependencyCheck:
    if redis is None:
        return DependencyCheck(status="not_configured")
    start = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_seconds):
            await redis.ping()
    except Exception as exc:
        logger.warning("readiness_check_failed", dependency="redis", error=type(exc).__name__)
        return DependencyCheck(status="unavailable")
    return DependencyCheck(status="ok", latency_ms=round((time.perf_counter() - start) * 1000, 2))


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness check (database and Redis)",
    responses={503: {"model": ReadinessResponse, "description": "A dependency is unavailable"}},
)
async def ready(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> JSONResponse:
    timeout = settings.readiness_timeout_seconds
    database = _check_database(getattr(request.app.state, "db", None), timeout)
    if settings.job_backend == "inline":
        # Lite profile (P13): no Redis by design; only the database is a dependency.
        checks = {"database": await database}
    else:
        database_check, redis_check = await asyncio.gather(
            database, _check_redis(getattr(request.app.state, "redis", None), timeout)
        )
        checks = {"database": database_check, "redis": redis_check}
    is_ready = all(check.status == "ok" for check in checks.values())
    body = ReadinessResponse(status="ready" if is_ready else "not_ready", checks=checks)
    return JSONResponse(body.model_dump(), status_code=200 if is_ready else 503)
