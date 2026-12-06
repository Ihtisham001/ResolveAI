# syntax=docker/dockerfile:1
# ResolveAI backend image. One image runs both the API and the worker (different commands).
# Only the development target exists so far; a slim production target is added in Phase 13.

FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    ORT_DISABLE_TELEMETRY=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Unprivileged runtime user.
RUN groupadd --system app && useradd --system --gid app --home-dir /app app

# ---------------------------------------------------------------- development
FROM base AS dev

# Install dependencies first (cached layer), then the project itself.
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-install-project

COPY app ./app
COPY ml_runtime ./ml_runtime
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --frozen

# Attachment storage (P3-T5): owned by the runtime user, outside /app and outside anything a web
# server serves. Compose mounts a named volume here, which takes this ownership on first use.
RUN mkdir -p /data/attachments && chown app:app /data/attachments && chmod 700 /data/attachments

USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
