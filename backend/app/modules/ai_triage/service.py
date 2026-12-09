"""Ticket analysis (P5-T8): classify and score sentiment, store the result, optionally apply.

Runs in the worker, never in a request. Each analysis is one transaction bound to the ticket's
organisation (``bind_tenant``), so RLS applies exactly as for the API; every query also names the
organisation. The models come from the registry's active rows (``ModelCache``).

* **Advisory by default.** The result is stored in ``ticket_ai_analyses`` and nothing on the ticket
  changes. Only when the organisation turned on ``auto_apply_ai_category`` (off by default), the
  ticket has no category yet, the prediction is confident enough and an active category carries
  that ML label, the category is set with ``category_source = 'ai'`` and a ``category_changed``
  event by the ``ai`` actor. A customer's or agent's choice is never replaced.
* **Idempotent.** The ticket row is locked first; a ticket that already has an analysis is left
  alone unless the run is a manual re-analysis.
* **Failures are recorded, not hidden.** A prediction error stores a ``failed`` row with the error
  class (never ticket text). A text with no words left after ``prepare()`` gets no label for that
  task, so the row is ``partial`` (or ``failed`` if neither task has a label).
* **No models, no row.** If the registry has no usable model for either task, nothing is stored
  and the ticket stays waiting; the sweeper retries once models are synced.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import bind_tenant
from app.modules.ai_triage.models import TicketAiAnalysis
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.organizations.models import Organization
from app.modules.sla.service import sla_columns
from app.modules.tickets.models import Ticket, TicketCategory, TicketEvent
from ml_runtime import REVIEW_THRESHOLD, ArtifactError, Classifier, Sentiment

logger = get_logger("app.ai_triage")

TASKS = ("classification", "sentiment")
# Organisation settings (organizations.settings, DATABASE_DESIGN §3.1).
AUTO_APPLY_SETTING = "auto_apply_ai_category"
THRESHOLD_SETTING = "ai_confidence_threshold"
MIN_THRESHOLD, MAX_THRESHOLD = 0.5, 0.99
MAX_ERROR_CHARS = 500


@dataclass(frozen=True)
class Loaded:
    row: MlModel
    predictor: Classifier | Sentiment


class ModelCache:
    """The registry's active model per task, loaded once per version.

    ``active()`` reads the registry on every call (one small query), so an operator's
    ``activate`` reaches running workers on their next job, without a restart.
    """

    def __init__(self, models_dir: Path | None = None) -> None:
        self._models_dir = models_dir
        self._loaded: dict[str, Loaded] = {}

    async def active(self, sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, Loaded]:
        # ml_models is global (no organisation, no RLS) and read-only for the app role.
        async with sessionmaker() as session, session.begin():
            rows = {task: await registry.active_model(session, task) for task in TASKS}
        out: dict[str, Loaded] = {}
        for task, row in rows.items():
            if row is None:
                continue
            cached = self._loaded.get(task)
            if cached is None or cached.row.id != row.id:
                try:
                    cached = Loaded(row, registry.load_predictor(row, self._models_dir))
                except ArtifactError as error:
                    logger.warning("ai_model_unavailable", task=task, error=str(error))
                    continue
                self._loaded[task] = cached
            out[task] = cached
        return out


def ticket_text(ticket: Ticket) -> str:
    return f"{ticket.subject}\n{ticket.description}"


def review_threshold(settings: dict[str, Any]) -> float:
    value = settings.get(THRESHOLD_SETTING)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return REVIEW_THRESHOLD
    if MIN_THRESHOLD <= value <= MAX_THRESHOLD:
        return float(value)
    return REVIEW_THRESHOLD


def auto_apply_enabled(settings: dict[str, Any]) -> bool:
    return settings.get(AUTO_APPLY_SETTING) is True


@dataclass(frozen=True)
class Outcome:
    result: str  # analysed | already_analysed | ticket_not_found | models_unavailable
    analysis_id: uuid.UUID | None = None
    status: str | None = None
    applied_category_id: uuid.UUID | None = None


def _error_text(error: BaseException) -> str:
    return type(error).__name__[:MAX_ERROR_CHARS]


async def analyse_ticket(
    sessionmaker: async_sessionmaker[AsyncSession],
    models: ModelCache,
    organization_id: uuid.UUID,
    ticket_id: uuid.UUID,
    *,
    reason: str,
    clock: Callable[[], datetime],
) -> Outcome:
    active = await models.active(sessionmaker)
    if not active:
        logger.warning("ai_analysis_waiting_for_models", ticket_id=str(ticket_id))
        return Outcome("models_unavailable")
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        async with session.begin():
            ticket = (
                await session.execute(
                    select(Ticket)
                    .where(Ticket.organization_id == organization_id, Ticket.id == ticket_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if ticket is None:
                return Outcome("ticket_not_found")
            if reason != "manual":
                done = await session.scalar(
                    select(
                        exists().where(
                            TicketAiAnalysis.organization_id == organization_id,
                            TicketAiAnalysis.ticket_id == ticket_id,
                        )
                    )
                )
                if done:
                    return Outcome("already_analysed")
            settings = (
                await session.execute(
                    select(Organization.settings).where(Organization.id == organization_id)
                )
            ).scalar_one()
            threshold = review_threshold(settings)
            analysis = _analyse(ticket, active, threshold, reason)
            analysis.organization_id = organization_id
            session.add(analysis)
            await session.flush()
            applied = None
            if auto_apply_enabled(settings):
                applied = await _auto_apply(session, ticket, analysis, clock)
            logger.info(
                "ai_analysis_stored",
                ticket_id=str(ticket_id),
                status=analysis.status,
                latency_ms=analysis.latency_ms,
                applied=applied is not None,
            )
            return Outcome("analysed", analysis.id, analysis.status, applied)


def _analyse(
    ticket: Ticket, active: dict[str, Loaded], threshold: float, reason: str
) -> TicketAiAnalysis:
    text = ticket_text(ticket)
    started = time.perf_counter()
    analysis = TicketAiAnalysis(
        id=uuid7(), ticket_id=ticket.id, reason=reason, review_threshold=threshold
    )
    try:
        clf = active.get("classification")
        if clf is not None and isinstance(clf.predictor, Classifier):
            analysis.classifier_model_id = clf.row.id
            category = clf.predictor.predict(text, threshold)
            if category is not None:
                analysis.category_label = category.label
                analysis.category_confidence = category.confidence
                analysis.category_top_k = [
                    {"label": s.label, "probability": s.probability} for s in category.top_k
                ]
                analysis.needs_review = category.needs_review
        sent = active.get("sentiment")
        if sent is not None and isinstance(sent.predictor, Sentiment):
            analysis.sentiment_model_id = sent.row.id
            sentiment = sent.predictor.predict(text)
            if sentiment is not None:
                analysis.sentiment_label = sentiment.label
                analysis.sentiment_score = sentiment.polarity
                analysis.sentiment_confidence = sentiment.confidence
    except Exception as error:  # a model bug must not lose the ticket's analysis record
        logger.exception("ai_prediction_failed", ticket_id=str(ticket.id))
        for column in (
            "category_label", "category_confidence", "category_top_k", "needs_review",
            "sentiment_label", "sentiment_score", "sentiment_confidence",
        ):  # fmt: skip
            setattr(analysis, column, None)
        analysis.error = _error_text(error)
    analysis.latency_ms = round((time.perf_counter() - started) * 1000)
    labels = (analysis.category_label is not None, analysis.sentiment_label is not None)
    if all(labels):
        analysis.status = "success"
    elif any(labels):
        analysis.status = "partial"
    else:
        analysis.status = "failed"
        analysis.error = analysis.error or "no prediction: no usable text or model"
    return analysis


async def _auto_apply(
    session: AsyncSession,
    ticket: Ticket,
    analysis: TicketAiAnalysis,
    clock: Callable[[], datetime],
) -> uuid.UUID | None:
    if ticket.category_id is not None or analysis.category_label is None or analysis.needs_review:
        return None
    matches = (
        (
            await session.execute(
                select(TicketCategory)
                .where(
                    TicketCategory.organization_id == ticket.organization_id,
                    TicketCategory.ml_label == analysis.category_label,
                    TicketCategory.is_active.is_(True),
                )
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    if len(matches) != 1:  # no category for this label, or ambiguous: leave it to an agent
        return None
    category = matches[0]
    await session.execute(
        update(Ticket)
        .where(Ticket.organization_id == ticket.organization_id, Ticket.id == ticket.id)
        .values(
            category_id=category.id,
            category_source="ai",
            # P9-T1: the category can select a different SLA policy.
            **await sla_columns(
                session,
                ticket.organization_id,
                priority=ticket.priority,
                category_id=category.id,
                created_at=ticket.created_at,
            ),
        )
    )
    session.add(
        TicketEvent(
            id=uuid7(),
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            actor_user_id=None,
            actor_type="ai",
            event_type="category_changed",
            from_value={"category_id": None, "source": None},
            to_value={"category_id": str(category.id), "source": "ai"},
            metadata_={
                "analysis_id": str(analysis.id),
                "confidence": analysis.category_confidence,
            },
            created_at=clock(),
        )
    )
    return category.id
