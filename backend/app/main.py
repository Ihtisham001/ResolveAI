"""FastAPI application factory.

Run locally:  ``uv run uvicorn app.main:app --reload``
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.core.database import Database
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.mailer import create_mailer
from app.core.middleware import RequestContextMiddleware
from app.core.redis import create_redis
from app.core.storage import LocalDiskStorage
from app.modules.ai_triage.queue import create_queue
from app.modules.ai_triage.router import router as ai_router
from app.modules.analytics.router import router as analytics_router
from app.modules.assignment.router import router as assignment_router
from app.modules.assistant.llm import from_settings as llm_from_settings
from app.modules.assistant.router import router as assistant_router
from app.modules.auth.invitations import InvitationAcceptance
from app.modules.auth.rate_limit import AuthRateLimiter
from app.modules.auth.registration import RegistrationService
from app.modules.auth.router import router as auth_router
from app.modules.auth.service import AuthService
from app.modules.customers.router import router as customers_router
from app.modules.health.router import router as health_router
from app.modules.imports.router import router as imports_router
from app.modules.insights.router import router as insights_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.knowledge.search import QueryEmbedder
from app.modules.notifications.router import router as notifications_router
from app.modules.similarity.router import router as similarity_router
from app.modules.sla.router import router as sla_router
from app.modules.tickets.router import portal_router as tickets_portal_router
from app.modules.tickets.router import router as tickets_router
from app.modules.users.router import router as users_router
from app.worker.cron_router import router as cron_router

if TYPE_CHECKING:
    from app.worker.inline import InlineQueue


def _inline_queue(settings: Settings, db: Database | None) -> "InlineQueue":
    # Imported here: the ML runtime is loaded only by processes that run jobs.
    from app.modules.ai_triage.service import ModelCache
    from app.modules.similarity.service import EmbedderCache
    from app.worker.inline import InlineQueue, worker_jobs

    functions, crons = worker_jobs()
    ctx: dict[str, Any] = {"db": db, "models": ModelCache(), "embedder": EmbedderCache()}
    return InlineQueue(functions, crons, ctx, concurrency=settings.inline_job_concurrency)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # One connection pool and one Redis client per process, closed on shutdown.
        app.state.db = Database.from_settings(settings)
        if settings.job_backend == "inline":
            # Lite profile (P13): no Redis; jobs run in this process (app/worker/inline.py).
            app.state.redis = None
            app.state.queue = _inline_queue(settings, app.state.db)
        else:
            app.state.redis = create_redis(settings)
            # Job queue for ticket analysis (P5-T8); enqueue failures never fail a request.
            app.state.queue = create_queue(settings)
        app.state.query_embedder = QueryEmbedder()  # loads the embedder on the first KB search
        app.state.llm = llm_from_settings(settings)  # P7-T4: none (passages only) by default
        # Auth endpoints answer 503 until both a database and a JWT secret are configured.
        if app.state.db is not None and settings.jwt_secret is not None:
            app.state.auth = AuthService(app.state.db, settings, redis=app.state.redis)
            app.state.registration = RegistrationService(app.state.auth, app.state.db)
            app.state.auth_rate_limiter = AuthRateLimiter(settings, app.state.redis)
            app.state.invitations = InvitationAcceptance(app.state.auth, app.state.db)
        try:
            yield
        finally:
            # Jobs first: inline jobs use the database pool.
            await app.state.queue.aclose()
            if app.state.redis is not None:
                await app.state.redis.aclose()
            if app.state.db is not None:
                await app.state.db.dispose()

    app = FastAPI(
        lifespan=lifespan,
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    # Set at startup by the lifespan. None until then (e.g. in tests that skip startup).
    app.state.db = None
    app.state.redis = None
    app.state.queue = None
    app.state.auth = None
    app.state.registration = None
    app.state.auth_rate_limiter = None
    app.state.invitations = None
    app.state.mailer = create_mailer(settings)
    # Attachment files (P3-T5). Creating it touches no disk; directories appear on first upload.
    app.state.storage = LocalDiskStorage(settings.attachments_dir)

    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    # Health is unversioned (used by hosting platforms); domain routers mount under api_v1_prefix.
    app.include_router(health_router)
    # Scheduled jobs of the lite profile (P13); 404 unless inline jobs and a cron secret are set.
    app.include_router(cron_router)
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(users_router, prefix=settings.api_v1_prefix)
    app.include_router(tickets_router, prefix=settings.api_v1_prefix)
    app.include_router(tickets_portal_router, prefix=settings.api_v1_prefix)
    app.include_router(customers_router, prefix=settings.api_v1_prefix)
    app.include_router(notifications_router, prefix=settings.api_v1_prefix)
    app.include_router(ai_router, prefix=settings.api_v1_prefix)
    app.include_router(similarity_router, prefix=settings.api_v1_prefix)
    app.include_router(knowledge_router, prefix=settings.api_v1_prefix)
    app.include_router(assistant_router, prefix=settings.api_v1_prefix)
    app.include_router(analytics_router, prefix=settings.api_v1_prefix)
    app.include_router(sla_router, prefix=settings.api_v1_prefix)
    app.include_router(assignment_router, prefix=settings.api_v1_prefix)
    app.include_router(insights_router, prefix=settings.api_v1_prefix)
    app.include_router(imports_router, prefix=settings.api_v1_prefix)

    return app


app = create_app()
