"""Request-side reads and settings for ticket analyses (P5-T8).

Runs in the request's ``TenantDb`` session, already bound to the caller's organisation (RLS), and
every query also names the organisation. A ticket of another organisation is a 404, like a
missing one.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.tenancy import TenantContext
from app.modules.ai_triage import priority as priority_signals
from app.modules.ai_triage.models import TicketAiAnalysis
from app.modules.ai_triage.schemas import (
    AiAnalysis,
    AiSettings,
    AnalysisModels,
    CategorySuggestion,
    ModelRef,
    PriorityRecommendation,
    ScoredCategory,
    SentimentResult,
    TicketAiAnalyses,
)
from app.modules.ai_triage.service import (
    AUTO_APPLY_SETTING,
    THRESHOLD_SETTING,
    auto_apply_enabled,
    review_threshold,
)
from app.modules.ml_models.models import MlModel
from app.modules.organizations.models import Organization
from app.modules.similarity import settings as dup
from app.modules.tickets.models import Ticket, TicketCategory
from app.modules.tickets.schemas import CategoryRef


class AnalysisReader:
    def __init__(self, session: AsyncSession, context: TenantContext) -> None:
        self._session = session
        self._org = context.organization_id

    async def _ticket_exists(self, ticket_id: uuid.UUID) -> None:
        found = await self._session.scalar(
            select(Ticket.id).where(Ticket.organization_id == self._org, Ticket.id == ticket_id)
        )
        if found is None:
            raise NotFoundError()

    async def analyses(self, ticket_id: uuid.UUID, *, history: bool) -> TicketAiAnalyses:
        await self._ticket_exists(ticket_id)
        statement = (
            select(TicketAiAnalysis)
            .where(
                TicketAiAnalysis.organization_id == self._org,
                TicketAiAnalysis.ticket_id == ticket_id,
            )
            .order_by(TicketAiAnalysis.created_at.desc(), TicketAiAnalysis.id.desc())
        )
        if not history:
            statement = statement.limit(1)
        rows = (await self._session.scalars(statement)).all()
        views = await self._views(rows)
        return TicketAiAnalyses(
            ticket_id=ticket_id,
            state="analysed" if views else "pending",
            latest=views[0] if views else None,
            history=views if history else [],
            priority=await self.priority(ticket_id, rows[0]) if rows else None,
        )

    async def priority(
        self, ticket_id: uuid.UUID, latest: TicketAiAnalysis | None = None
    ) -> PriorityRecommendation | None:
        """The recommended priority from the latest analysis and current signals (P6-T4)."""
        if latest is None:
            latest = await self._session.scalar(
                select(TicketAiAnalysis)
                .where(
                    TicketAiAnalysis.organization_id == self._org,
                    TicketAiAnalysis.ticket_id == ticket_id,
                )
                .order_by(TicketAiAnalysis.created_at.desc(), TicketAiAnalysis.id.desc())
                .limit(1)
            )
            if latest is None:
                return None
        ticket = await self._session.scalar(
            select(Ticket).where(Ticket.organization_id == self._org, Ticket.id == ticket_id)
        )
        if ticket is None:
            raise NotFoundError()
        return await priority_signals.recommendation(
            self._session, self._org, ticket, latest, await self._stored_settings()
        )

    async def analysis_category_label(
        self, ticket_id: uuid.UUID, analysis_id: uuid.UUID
    ) -> str | None:
        """The category label of one of the ticket's analyses (404 if it is not the ticket's)."""
        row = (
            await self._session.execute(
                select(TicketAiAnalysis.category_label).where(
                    TicketAiAnalysis.organization_id == self._org,
                    TicketAiAnalysis.ticket_id == ticket_id,
                    TicketAiAnalysis.id == analysis_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        label: str | None = row[0]
        return label

    async def _views(self, rows: Sequence[TicketAiAnalysis]) -> list[AiAnalysis]:
        model_ids = {
            m for r in rows for m in (r.classifier_model_id, r.sentiment_model_id) if m is not None
        }
        models: dict[uuid.UUID, ModelRef] = {}
        if model_ids:
            for model in await self._session.scalars(
                select(MlModel).where(MlModel.id.in_(model_ids))
            ):
                models[model.id] = ModelRef(name=model.name, version=model.version)
        categories = await categories_by_label(self._session, self._org)
        return [_view(row, models, categories) for row in rows]

    async def settings(self) -> AiSettings:
        stored = await self._stored_settings()
        return AiSettings(
            auto_apply_ai_category=auto_apply_enabled(stored),
            ai_confidence_threshold=review_threshold(stored),
            duplicate_suggestions_enabled=dup.suggestions_enabled(stored),
            duplicate_threshold=dup.duplicate_threshold(stored),
        )

    async def update_settings(self, changes: dict[str, Any]) -> AiSettings:
        stored = dict(await self._stored_settings(lock=True))
        if "auto_apply_ai_category" in changes:
            stored[AUTO_APPLY_SETTING] = changes["auto_apply_ai_category"]
        if "ai_confidence_threshold" in changes:
            stored[THRESHOLD_SETTING] = changes["ai_confidence_threshold"]
        if "duplicate_suggestions_enabled" in changes:
            stored[dup.ENABLED_SETTING] = changes["duplicate_suggestions_enabled"]
        if "duplicate_threshold" in changes:
            stored[dup.THRESHOLD_SETTING] = changes["duplicate_threshold"]
        await self._session.execute(
            update(Organization).where(Organization.id == self._org).values(settings=stored)
        )
        return await self.settings()

    async def _stored_settings(self, *, lock: bool = False) -> dict[str, Any]:
        statement = select(Organization.settings).where(Organization.id == self._org)
        if lock:
            statement = statement.with_for_update()
        settings: dict[str, Any] = (await self._session.execute(statement)).scalar_one()
        return settings


async def categories_by_label(
    session: AsyncSession, organization_id: uuid.UUID
) -> dict[str, CategoryRef]:
    """Active categories by ML label; a label shared by two categories maps to none."""
    rows = await session.scalars(
        select(TicketCategory).where(
            TicketCategory.organization_id == organization_id,
            TicketCategory.is_active.is_(True),
            TicketCategory.ml_label.is_not(None),
        )
    )
    found: dict[str, list[TicketCategory]] = {}
    for category in rows:
        if category.ml_label is None:  # excluded by the query; keeps the type narrow
            continue
        found.setdefault(category.ml_label, []).append(category)
    return {
        label: CategoryRef(id=c[0].id, key=c[0].key, name=c[0].name)
        for label, c in found.items()
        if len(c) == 1
    }


def _view(
    row: TicketAiAnalysis, models: dict[uuid.UUID, ModelRef], categories: dict[str, CategoryRef]
) -> AiAnalysis:
    category = None
    # The CHECK constraints keep each task's columns all set or all NULL.
    if (
        row.category_label is not None
        and row.category_confidence is not None
        and row.needs_review is not None
    ):
        category = CategorySuggestion(
            label=row.category_label,
            confidence=row.category_confidence,
            needs_review=row.needs_review,
            review_threshold=row.review_threshold,
            category=categories.get(row.category_label),
            top_k=[
                ScoredCategory(
                    label=s["label"],
                    probability=s["probability"],
                    category=categories.get(s["label"]),
                )
                for s in row.category_top_k or []
            ],
        )
    sentiment = None
    if (
        row.sentiment_label is not None
        and row.sentiment_score is not None
        and row.sentiment_confidence is not None
    ):
        sentiment = SentimentResult(
            label=row.sentiment_label,
            score=row.sentiment_score,
            confidence=row.sentiment_confidence,
        )
    return AiAnalysis(
        id=row.id,
        status=row.status,
        reason=row.reason,
        category=category,
        sentiment=sentiment,
        models=AnalysisModels(
            classification=models.get(row.classifier_model_id) if row.classifier_model_id else None,
            sentiment=models.get(row.sentiment_model_id) if row.sentiment_model_id else None,
        ),
        error=row.error,
        latency_ms=row.latency_ms,
        created_at=row.created_at,
    )
