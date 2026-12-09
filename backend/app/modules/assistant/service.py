"""Reply suggestions (P7-T4, P7-T5; FR-6.4 to FR-6.7). Runs in the request (local: within the
LLM timeout); every step is bound to the caller's organisation (RLS) and names it.

1. **Query:** the ticket's subject and description, plus the customer's latest public message.
2. **Retrieve:** the knowledge base's hybrid search; at most ``SOURCES`` passages, at most
   ``PER_ARTICLE`` from one article, numbered [1] … [n].
3. **Sufficiency gate (FR-6.5):** if no passage is at least ``SUFFICIENCY_THRESHOLD`` similar
   (chosen on the dev half of the P7-T3 evaluation), the answer is "not enough information" and
   the LLM is not called.
4. **Generate:** the versioned grounded prompt; temperature 0.2.
5. **Validate:** invalid citations and uncited policy-like sentences are flagged; the model's
   ``INSUFFICIENT`` counts as "not enough information".
6. **LLM unavailable (FR-6.7):** off, unreachable or timed out → the passages alone.
7. **Audit (FR-6.6):** every request is stored with what was retrieved (ids and scores), the model
   and prompt version, the outcome, the draft and the flags. Later the agent's decision (used with
   the sent message, or discarded) is recorded. **Nothing is ever sent by the assistant.**
"""

import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.modules.assistant import grounding
from app.modules.assistant.llm import Llm, LlmUnavailableError
from app.modules.assistant.models import ResponseSuggestion
from app.modules.assistant.schemas import (
    ReplySuggestion,
    SuggestionSource,
    SuggestionValidation,
)
from app.modules.knowledge.models import KnowledgeChunk
from app.modules.knowledge.search import Hit, QueryEmbedder, hybrid_search
from app.modules.tickets.errors import FieldError
from app.modules.tickets.models import Ticket, TicketMessage

logger = get_logger("app.assistant")

SUFFICIENCY_THRESHOLD = 0.427  # ml/reports/rag/RETRIEVAL_REPORT.md, chosen on dev only
SOURCES = 5
PER_ARTICLE = 2
QUERY_CHARS = 2000
SNIPPET = 400
MESSAGES = {
    "insufficient_context": "Not enough information in the knowledge base to answer this. "
    "Consider escalating or adding an article.",
    "llm_unavailable": "AI drafting is unavailable right now. These knowledge base passages may "
    "help you reply.",
    "answered": "Review the draft and its sources before sending.",
    "flagged": "Check the flagged sentences before sending: they state numbers, money or times "
    "without citing a source, or cite a source that does not exist.",
}


def select_sources(hits: Sequence[Hit]) -> list[Hit]:
    """Best first, at most ``SOURCES``, at most ``PER_ARTICLE`` per article."""
    per_article: dict[uuid.UUID, int] = {}
    chosen: list[Hit] = []
    for hit in hits:
        if per_article.get(hit.article_id, 0) >= PER_ARTICLE:
            continue
        per_article[hit.article_id] = per_article.get(hit.article_id, 0) + 1
        chosen.append(hit)
        if len(chosen) == SOURCES:
            break
    return chosen


def is_sufficient(hits: Sequence[Hit], threshold: float = SUFFICIENCY_THRESHOLD) -> bool:
    best = max((h.similarity for h in hits if h.similarity is not None), default=None)
    return best is not None and best >= threshold


class ReplyAssistant:
    def __init__(
        self,
        session: AsyncSession,
        context: TenantContext,
        *,
        embedder: QueryEmbedder,
        llm: Llm,
    ) -> None:
        self._session = session
        self._org = context.organization_id
        self._user = context.user_id
        self._embedder = embedder
        self._llm = llm

    async def suggest(self, ticket_id: uuid.UUID) -> ReplySuggestion:
        started = time.perf_counter()
        ticket = await self._ticket(ticket_id)
        query = await self._query(ticket)
        embedded = await self._embedder.vector(self._session, query)
        _, hits = await hybrid_search(self._session, self._org, query, embedded, limit=20)
        sources = select_sources(hits)

        outcome, draft, validation = "insufficient_context", None, None
        if is_sufficient(sources):
            prompt = grounding.build_prompt(
                grounding.load_template(), [self._source(i, h) for i, h in enumerate(sources)],
                query,
            )  # fmt: skip
            try:
                raw = await self._llm.generate(prompt)
            except LlmUnavailableError as error:
                logger.warning("llm_unavailable", ticket_id=str(ticket_id), error=str(error))
                outcome = "llm_unavailable"
            else:
                checked = grounding.validate(raw, len(sources))
                if checked.declined:
                    outcome = "insufficient_context"
                else:
                    outcome, draft = "answered", raw
                    validation = {**asdict(checked), "ok": checked.ok}
                    validation.pop("declined")

        row = ResponseSuggestion(
            id=uuid7(),
            organization_id=self._org,
            ticket_id=ticket.id,
            requested_by=self._user,
            query_text=query,
            retrieved=[
                {
                    "number": i + 1,
                    "chunk_id": str(h.chunk_id),
                    "article_id": str(h.article_id),
                    "title": h.detail["title"],
                    "heading_path": h.detail["heading_path"],
                    "similarity": h.similarity,
                    "score": round(h.score, 6),
                }
                for i, h in enumerate(sources)
            ],
            outcome=outcome,
            draft=draft,
            validation=validation or {},
            llm_model=self._llm.model,
            prompt_version=grounding.PROMPT_VERSION,
            latency_ms=round(1000 * (time.perf_counter() - started)),
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        logger.info(
            "reply_suggested", ticket_id=str(ticket_id), outcome=outcome,
            sources=len(sources), latency_ms=row.latency_ms,
        )  # fmt: skip
        return await self.view(row)

    async def get(self, suggestion_id: uuid.UUID) -> ReplySuggestion:
        return await self.view(await self._row(suggestion_id))

    async def decide(
        self, suggestion_id: uuid.UUID, status: str, message_id: uuid.UUID | None
    ) -> ReplySuggestion:
        row = await self._row(suggestion_id, lock=True)
        if row.status != "generated":
            raise ConflictError("This suggestion was already marked used or discarded.")
        if message_id is not None:
            message = await self._session.scalar(
                select(TicketMessage).where(
                    TicketMessage.organization_id == self._org,
                    TicketMessage.id == message_id,
                    TicketMessage.ticket_id == row.ticket_id,
                    TicketMessage.author_user_id == self._user,
                    TicketMessage.visibility == "public",
                )
            )
            if message is None:
                raise FieldError("message_id", "not your public reply on this ticket")
        await self._session.execute(
            update(ResponseSuggestion)
            .where(ResponseSuggestion.organization_id == self._org, ResponseSuggestion.id == row.id)
            .values(status=status, sent_message_id=message_id, decided_at=datetime.now(UTC))
        )
        await self._session.refresh(row)
        return await self.view(row)

    # ------------------------------------------------------------------------------ helpers

    async def _ticket(self, ticket_id: uuid.UUID) -> Ticket:
        ticket = await self._session.scalar(
            select(Ticket).where(Ticket.organization_id == self._org, Ticket.id == ticket_id)
        )
        if ticket is None:
            raise NotFoundError()
        return ticket

    async def _query(self, ticket: Ticket) -> str:
        latest = await self._session.scalar(
            select(TicketMessage.body)
            .where(
                TicketMessage.organization_id == self._org,
                TicketMessage.ticket_id == ticket.id,
                TicketMessage.author_type == "customer",
                TicketMessage.visibility == "public",
            )
            .order_by(TicketMessage.created_at.desc(), TicketMessage.id.desc())
            .limit(1)
        )
        parts = [ticket.subject, ticket.description]
        if latest and latest.strip() not in ticket.description:
            parts.append(latest)
        return "\n".join(p.strip() for p in parts if p and p.strip())[:QUERY_CHARS]

    @staticmethod
    def _source(index: int, hit: Hit) -> grounding.Source:
        return grounding.Source(
            index + 1, hit.detail["title"], hit.detail["heading_path"], hit.detail["content"]
        )

    async def _row(self, suggestion_id: uuid.UUID, *, lock: bool = False) -> ResponseSuggestion:
        statement = select(ResponseSuggestion).where(
            ResponseSuggestion.organization_id == self._org, ResponseSuggestion.id == suggestion_id
        )
        if lock:
            statement = statement.with_for_update()
        row = await self._session.scalar(statement)
        if row is None:
            raise NotFoundError()
        return row

    async def view(self, row: ResponseSuggestion) -> ReplySuggestion:
        chunk_ids = [uuid.UUID(r["chunk_id"]) for r in row.retrieved]
        contents: dict[uuid.UUID, str] = {}
        if chunk_ids:
            for chunk_id, content in await self._session.execute(
                select(KnowledgeChunk.id, KnowledgeChunk.content).where(
                    KnowledgeChunk.organization_id == self._org, KnowledgeChunk.id.in_(chunk_ids)
                )
            ):
                contents[chunk_id] = content
        sources = [
            SuggestionSource(
                number=r["number"],
                article_id=uuid.UUID(r["article_id"]),
                title=r["title"],
                heading_path=r["heading_path"],
                snippet=_snippet(contents.get(uuid.UUID(r["chunk_id"]), "")),
                similarity=r["similarity"],
            )
            for r in row.retrieved
        ]
        validation = SuggestionValidation(**row.validation) if row.validation else None
        flagged = validation is not None and not validation.ok
        message = MESSAGES["flagged" if flagged else row.outcome]
        return ReplySuggestion(
            id=row.id,
            ticket_id=row.ticket_id,
            outcome=row.outcome,
            draft=row.draft,
            message=message,
            sources=sources,
            validation=validation,
            model=row.llm_model,
            prompt_version=row.prompt_version,
            status=row.status,
            sent_message_id=row.sent_message_id,
            latency_ms=row.latency_ms,
            created_at=row.created_at,
        )


def _snippet(content: str) -> str:
    return content if len(content) <= SNIPPET else content[: SNIPPET - 1].rstrip() + "…"
