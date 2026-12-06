"""Similar tickets and ticket links in requests (P6-T3, FR-5.2 to FR-5.4).

Runs in the request's ``TenantDb`` session, already bound to the caller's organisation (RLS), and
every query also names the organisation. A ticket of another organisation is a 404, like a
missing one; a link target of another organisation is refused exactly like a missing one.

* **Similar tickets** are the nearest neighbours by cosine distance among the organisation's
  tickets embedded by the *active* embedding model, created within ``WINDOW_DAYS``. The HNSW scan
  is iterative (pgvector ``hnsw.iterative_scan``) so the organisation filter cannot starve the
  result (risk R-07); rows are re-sorted exactly afterwards.
* **Possible duplicates are not stored** (D-P6T3-1). A neighbour is flagged when its similarity is
  at or above the organisation's ``duplicate_threshold``, suggestions are on, and no agent has
  decided about the pair as a duplicate. Only decisions are stored, in ``ticket_links``.
* **Links never change the tickets.** Confirming a link records ``ticket_linked`` on both tickets;
  nothing is closed, merged or deleted. Rejecting records ``ticket_unlinked`` when it removes a
  confirmed link, otherwise ``duplicate_suggestion_rejected`` on the ticket it was made from.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.ids import uuid7
from app.core.tenancy import TenantContext
from app.modules.ai_triage.schemas import ModelRef
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.organizations.models import Organization
from app.modules.similarity import settings as dup
from app.modules.similarity.models import TicketEmbedding, TicketLink
from app.modules.similarity.schemas import (
    CreateLink,
    LinkedTicket,
    LinkRef,
    SimilarTicket,
    SimilarTickets,
    TicketLinkOut,
)
from app.modules.tickets.errors import FieldError
from app.modules.tickets.models import Ticket, TicketCategory, TicketEvent, TicketMessage
from app.modules.tickets.schemas import CategoryRef, UserRef
from app.modules.users.models import User

TASK = "embedding"
WINDOW_DAYS = 365
DEFAULT_LIMIT, MAX_LIMIT = 5, 10
EF_SEARCH = 100  # candidates per HNSW scan step (pgvector default 40)
REPLY_CHARS = 240


class SimilarityReader:
    def __init__(self, session: AsyncSession, context: TenantContext) -> None:
        self._session = session
        self._org = context.organization_id
        self._user = context.user_id

    # ------------------------------------------------------------------------ similar tickets

    async def similar(self, ticket_id: uuid.UUID, limit: int = DEFAULT_LIMIT) -> SimilarTickets:
        await self._tickets({ticket_id})
        stored = await self._settings()
        model = await registry.active_model(self._session, TASK)
        result = SimilarTickets(
            ticket_id=ticket_id,
            state="unavailable",
            model=ModelRef(name=model.name, version=model.version) if model else None,
            duplicate_threshold=dup.duplicate_threshold(stored),
            suggestions_enabled=dup.suggestions_enabled(stored),
            window_days=WINDOW_DAYS,
            items=[],
        )
        if model is None:
            return result
        vector = await self._vector(ticket_id, model)
        if vector is None:
            return result.model_copy(update={"state": "pending"})

        distance = TicketEmbedding.embedding.cosine_distance(vector)
        await self._session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        await self._session.execute(text("SET LOCAL hnsw.ef_search = 100"))  # EF_SEARCH
        since = datetime.now(UTC) - timedelta(days=WINDOW_DAYS)
        rows = (
            await self._session.execute(
                select(TicketEmbedding.ticket_id, distance.label("distance"))
                .join(
                    Ticket,
                    and_(
                        Ticket.organization_id == TicketEmbedding.organization_id,
                        Ticket.id == TicketEmbedding.ticket_id,
                    ),
                )
                .where(
                    TicketEmbedding.organization_id == self._org,
                    TicketEmbedding.model_id == model.id,
                    TicketEmbedding.ticket_id != ticket_id,
                    Ticket.created_at >= since,
                )
                .order_by(distance)
                .limit(limit)
            )
        ).all()
        neighbours = sorted(((r.ticket_id, 1.0 - float(r.distance)) for r in rows),
                            key=lambda n: (-n[1], str(n[0])))  # fmt: skip
        others = {n for n, _ in neighbours}
        tickets = await self._linked_tickets(others)
        links = await self._links_between(ticket_id, others)
        users = await self._user_refs({link.decided_by for ls in links.values() for link in ls})
        items = []
        for other, similarity in neighbours:
            pair = links.get(other, [])
            decided = any(link.link_type == "duplicate" for link in pair)
            items.append(
                SimilarTicket(
                    ticket=tickets[other],
                    similarity=round(similarity, 4),
                    possible_duplicate=result.suggestions_enabled
                    and similarity >= result.duplicate_threshold
                    and not decided,
                    links=[_link_ref(link, users) for link in pair],
                )
            )
        return result.model_copy(update={"state": "ready", "items": items})

    async def _vector(self, ticket_id: uuid.UUID, model: MlModel) -> Any | None:
        return await self._session.scalar(
            select(TicketEmbedding.embedding).where(
                TicketEmbedding.organization_id == self._org,
                TicketEmbedding.ticket_id == ticket_id,
                TicketEmbedding.model_id == model.id,
            )
        )

    # ------------------------------------------------------------------------------ links

    async def links(self, ticket_id: uuid.UUID) -> list[TicketLinkOut]:
        """Confirmed links of the ticket, newest decision first."""
        await self._tickets({ticket_id})
        rows = (
            await self._session.scalars(
                select(TicketLink)
                .where(
                    TicketLink.organization_id == self._org,
                    TicketLink.status == "confirmed",
                    or_(
                        TicketLink.source_ticket_id == ticket_id,
                        TicketLink.target_ticket_id == ticket_id,
                    ),
                )
                .order_by(TicketLink.decided_at.desc(), TicketLink.id.desc())
            )
        ).all()
        return await self._link_views(ticket_id, list(rows))

    async def confirm(self, ticket_id: uuid.UUID, body: CreateLink) -> TicketLinkOut:
        target = body.target_ticket_id
        tickets = await self._lock_pair(ticket_id, target)
        link = await self._pair_link(ticket_id, target, body.link_type)
        if link is not None and link.status == "confirmed":
            return (await self._link_views(ticket_id, [link]))[0]
        similarity = await self._similarity(ticket_id, target)
        now = datetime.now(UTC)
        if link is None:
            link = TicketLink(
                id=uuid7(),
                organization_id=self._org,
                source_ticket_id=ticket_id,
                target_ticket_id=target,
                link_type=body.link_type,
            )
            self._session.add(link)
        link.status, link.origin, link.similarity = "confirmed", body.origin, similarity
        link.decided_by, link.decided_at = self._user, now
        await self._session.flush()
        for this, other in ((ticket_id, target), (target, ticket_id)):
            self._event(this, "ticket_linked", link, tickets[other], now)
        await self._session.flush()
        return (await self._link_views(ticket_id, [link]))[0]

    async def reject(
        self, ticket_id: uuid.UUID, target: uuid.UUID, link_type: str
    ) -> TicketLinkOut:
        tickets = await self._lock_pair(ticket_id, target)
        link = await self._pair_link(ticket_id, target, link_type)
        if link is not None and link.status == "rejected":
            return (await self._link_views(ticket_id, [link]))[0]
        now = datetime.now(UTC)
        was_confirmed = link is not None
        if link is None:
            link = TicketLink(
                id=uuid7(),
                organization_id=self._org,
                source_ticket_id=ticket_id,
                target_ticket_id=target,
                link_type=link_type,
                origin="suggestion",
                similarity=await self._similarity(ticket_id, target),
            )
            self._session.add(link)
        link.status, link.decided_by, link.decided_at = "rejected", self._user, now
        await self._session.flush()
        if was_confirmed:
            for this, other in ((ticket_id, target), (target, ticket_id)):
                self._event(this, "ticket_unlinked", link, tickets[other], now)
        else:
            self._event(ticket_id, "duplicate_suggestion_rejected", link, tickets[target], now)
        await self._session.flush()
        return (await self._link_views(ticket_id, [link]))[0]

    async def _lock_pair(self, ticket_id: uuid.UUID, target: uuid.UUID) -> dict[uuid.UUID, Ticket]:
        """Both tickets, row-locked in id order (decisions about one pair run one at a time)."""
        await self._tickets({ticket_id})
        if target == ticket_id:
            raise FieldError("target_ticket_id", "a ticket cannot be linked to itself")
        rows = (
            await self._session.scalars(
                select(Ticket)
                .where(Ticket.organization_id == self._org, Ticket.id.in_({ticket_id, target}))
                .order_by(Ticket.id)
                .with_for_update()
            )
        ).all()
        found = {row.id: row for row in rows}
        if ticket_id not in found:
            raise NotFoundError()
        if target not in found:
            raise FieldError("target_ticket_id", "no such ticket")
        return found

    async def _pair_link(
        self, ticket_id: uuid.UUID, target: uuid.UUID, link_type: str
    ) -> TicketLink | None:
        result = await self._session.scalars(
            select(TicketLink).where(
                TicketLink.organization_id == self._org,
                TicketLink.link_type == link_type,
                or_(
                    and_(
                        TicketLink.source_ticket_id == ticket_id,
                        TicketLink.target_ticket_id == target,
                    ),
                    and_(
                        TicketLink.source_ticket_id == target,
                        TicketLink.target_ticket_id == ticket_id,
                    ),
                ),
            )
        )
        return result.one_or_none()

    async def _similarity(self, a: uuid.UUID, b: uuid.UUID) -> float | None:
        """Cosine similarity of the two tickets under the active embedder, if both have one."""
        model = await registry.active_model(self._session, TASK)
        if model is None:
            return None
        vectors = {
            row.ticket_id: np.asarray(row.embedding, dtype=np.float64)
            for row in await self._session.execute(
                select(TicketEmbedding.ticket_id, TicketEmbedding.embedding).where(
                    TicketEmbedding.organization_id == self._org,
                    TicketEmbedding.ticket_id.in_({a, b}),
                    TicketEmbedding.model_id == model.id,
                )
            )
        }
        if len(vectors) != 2:
            return None
        cosine = float(vectors[a] @ vectors[b]) / float(
            np.linalg.norm(vectors[a]) * np.linalg.norm(vectors[b])
        )
        return round(cosine, 4)

    def _event(
        self, ticket_id: uuid.UUID, event_type: str, link: TicketLink, other: Ticket, now: datetime
    ) -> None:
        self._session.add(
            TicketEvent(
                id=uuid7(),
                organization_id=self._org,
                ticket_id=ticket_id,
                actor_user_id=self._user,
                actor_type="user",
                event_type=event_type,
                metadata_={
                    "link_id": str(link.id),
                    "link_type": link.link_type,
                    "other_ticket_id": str(other.id),
                    "other_reference": other.reference,
                    "origin": link.origin,
                    "similarity": link.similarity,
                },
                created_at=now,
            )
        )

    # ------------------------------------------------------------------------------ helpers

    async def _settings(self) -> dict[str, Any]:
        stored: dict[str, Any] = (
            await self._session.execute(
                select(Organization.settings).where(Organization.id == self._org)
            )
        ).scalar_one()
        return stored

    async def _tickets(self, ids: set[uuid.UUID]) -> None:
        found = set(
            await self._session.scalars(
                select(Ticket.id).where(Ticket.organization_id == self._org, Ticket.id.in_(ids))
            )
        )
        if found != ids:
            raise NotFoundError()

    async def _links_between(
        self, ticket_id: uuid.UUID, others: set[uuid.UUID]
    ) -> dict[uuid.UUID, list[TicketLink]]:
        if not others:
            return {}
        rows = await self._session.scalars(
            select(TicketLink)
            .where(
                TicketLink.organization_id == self._org,
                or_(
                    and_(
                        TicketLink.source_ticket_id == ticket_id,
                        TicketLink.target_ticket_id.in_(others),
                    ),
                    and_(
                        TicketLink.target_ticket_id == ticket_id,
                        TicketLink.source_ticket_id.in_(others),
                    ),
                ),
            )
            .order_by(TicketLink.decided_at.desc())
        )
        out: dict[uuid.UUID, list[TicketLink]] = {}
        for link in rows:
            other = (
                link.target_ticket_id
                if link.source_ticket_id == ticket_id
                else link.source_ticket_id
            )
            out.setdefault(other, []).append(link)
        return out

    async def _link_views(
        self, ticket_id: uuid.UUID, rows: list[TicketLink]
    ) -> list[TicketLinkOut]:
        def other(link: TicketLink) -> uuid.UUID:
            return (
                link.target_ticket_id
                if link.source_ticket_id == ticket_id
                else link.source_ticket_id
            )

        tickets = await self._linked_tickets({other(link) for link in rows})
        users = await self._user_refs({link.decided_by for link in rows})
        return [
            TicketLinkOut(
                id=link.id,
                ticket=tickets[other(link)],
                link_type=link.link_type,
                status=link.status,
                origin=link.origin,
                similarity=link.similarity,
                decided_by=users.get(link.decided_by),
                decided_at=link.decided_at,
            )
            for link in rows
        ]

    async def _linked_tickets(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, LinkedTicket]:
        if not ids:
            return {}
        tickets = (
            await self._session.scalars(
                select(Ticket).where(Ticket.organization_id == self._org, Ticket.id.in_(ids))
            )
        ).all()
        category_ids = {t.category_id for t in tickets if t.category_id is not None}
        categories = {}
        if category_ids:
            for c in await self._session.scalars(
                select(TicketCategory).where(
                    TicketCategory.organization_id == self._org,
                    TicketCategory.id.in_(category_ids),
                )
            ):
                categories[c.id] = CategoryRef(id=c.id, key=c.key, name=c.name)
        ranked = (
            select(
                TicketMessage.ticket_id,
                TicketMessage.body,
                func.row_number()
                .over(
                    partition_by=TicketMessage.ticket_id,
                    order_by=(TicketMessage.created_at.desc(), TicketMessage.id.desc()),
                )
                .label("n"),
            )
            .where(
                TicketMessage.organization_id == self._org,
                TicketMessage.ticket_id.in_(ids),
                TicketMessage.author_type == "agent",
                TicketMessage.visibility == "public",
            )
            .subquery()
        )
        replies = {
            row.ticket_id: row.body
            for row in await self._session.execute(
                select(ranked.c.ticket_id, ranked.c.body).where(ranked.c.n == 1)
            )
        }
        return {
            t.id: LinkedTicket(
                id=t.id,
                reference=t.reference,
                subject=t.subject,
                status=t.status,
                priority=t.priority,
                category=categories.get(t.category_id) if t.category_id else None,
                created_at=t.created_at,
                resolved_at=t.resolved_at,
                latest_agent_reply=_snippet(replies.get(t.id)),
            )
            for t in tickets
        }

    async def _user_refs(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, UserRef]:
        if not ids:
            return {}
        rows = await self._session.execute(
            select(User.id, User.full_name).where(
                User.organization_id == self._org, User.id.in_(ids)
            )
        )
        return {row.id: UserRef(id=row.id, full_name=row.full_name) for row in rows}


def _snippet(body: str | None) -> str | None:
    if body is None:
        return None
    flat = " ".join(body.split())
    return flat if len(flat) <= REPLY_CHARS else flat[: REPLY_CHARS - 1].rstrip() + "…"


def _link_ref(link: TicketLink, users: dict[uuid.UUID, UserRef]) -> LinkRef:
    return LinkRef(
        id=link.id,
        link_type=link.link_type,
        status=link.status,
        decided_by=users.get(link.decided_by),
        decided_at=link.decided_at,
    )
