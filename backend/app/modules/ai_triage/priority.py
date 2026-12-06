"""Priority recommendation signals (P6-T4): read the current signals and score them.

Computed when the analysis is read (like possible duplicates, D-P6T3-1), so the counts are always
current: a third report of an incident raises the first ticket's recommendation too. Runs in the
request's ``TenantDb`` session (RLS) and every query names the organisation.

* **Repeat contacts:** the same customer's other tickets created in the 7 days before this one.
* **Duplicate cluster:** tickets of *other* customers created within 24 hours either side of this
  one whose similarity (active embedder) is at or above the organisation's ``duplicate_threshold``.
  Unknown (a note, no points) while this ticket has no embedding or no embedder is active.
"""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai_triage.models import TicketAiAnalysis
from app.modules.ai_triage.schemas import PriorityReason, PriorityRecommendation
from app.modules.ml_models import service as registry
from app.modules.similarity import settings as dup
from app.modules.similarity.models import TicketEmbedding
from app.modules.tickets.models import Ticket
from ml_runtime.priority import Signals, recommend

REPEAT_WINDOW = timedelta(days=7)
CLUSTER_WINDOW = timedelta(hours=24)


async def recommendation(
    session: AsyncSession,
    organization_id: uuid.UUID,
    ticket: Ticket,
    analysis: TicketAiAnalysis,
    settings: dict[str, object],
) -> PriorityRecommendation:
    signals = Signals(
        text=f"{ticket.subject}\n{ticket.description}",
        category=analysis.category_label,
        sentiment=analysis.sentiment_label,
        polarity=analysis.sentiment_score,
        repeat_contacts_7d=await _repeat_contacts(session, organization_id, ticket),
        duplicate_cluster_24h=await _duplicate_cluster(
            session, organization_id, ticket, dup.duplicate_threshold(settings)
        ),
    )
    result = recommend(signals)
    return PriorityRecommendation(
        analysis_id=analysis.id,
        level=result.level,
        score=result.score,
        reasons=[
            PriorityReason(code=r.code, points=r.points, detail=r.detail) for r in result.reasons
        ],
        notes=list(result.notes),
        capped_by_sentiment_rule=result.capped_by_sentiment_rule,
        rules_version=result.rules_version,
    )


async def _repeat_contacts(
    session: AsyncSession, organization_id: uuid.UUID, ticket: Ticket
) -> int:
    count = await session.scalar(
        select(func.count()).where(
            Ticket.organization_id == organization_id,
            Ticket.customer_id == ticket.customer_id,
            Ticket.id != ticket.id,
            Ticket.created_at >= ticket.created_at - REPEAT_WINDOW,
            Ticket.created_at < ticket.created_at,
        )
    )
    return int(count or 0)


async def _duplicate_cluster(
    session: AsyncSession, organization_id: uuid.UUID, ticket: Ticket, threshold: float
) -> int | None:
    model = await registry.active_model(session, "embedding")
    if model is None:
        return None
    vector = await session.scalar(
        select(TicketEmbedding.embedding).where(
            TicketEmbedding.organization_id == organization_id,
            TicketEmbedding.ticket_id == ticket.id,
            TicketEmbedding.model_id == model.id,
        )
    )
    if vector is None:
        return None
    count = await session.scalar(
        select(func.count())
        .select_from(TicketEmbedding)
        .join(
            Ticket,
            (Ticket.organization_id == TicketEmbedding.organization_id)
            & (Ticket.id == TicketEmbedding.ticket_id),
        )
        .where(
            TicketEmbedding.organization_id == organization_id,
            TicketEmbedding.model_id == model.id,
            Ticket.id != ticket.id,
            Ticket.customer_id != ticket.customer_id,
            Ticket.created_at >= ticket.created_at - CLUSTER_WINDOW,
            Ticket.created_at <= ticket.created_at + CLUSTER_WINDOW,
            TicketEmbedding.embedding.cosine_distance(vector) <= 1.0 - threshold,
        )
    )
    return int(count or 0)
