"""Knowledge base articles (P7-T1, FR-6.1): role-aware reads and versioned changes.

* Readers with ``kb.read`` only see **published** articles; any other article is a 404 for them,
  as for an article of another organisation. ``kb.manage`` sees and changes every article.
* Every change needs ``If-Match`` with the version the editor saw (409 when stale), like tickets.
* "Delete" archives: nothing is removed. An archived article can be edited and published again.
* Publishing and archiving are written to the audit log.
* **Indexing (P7-T2):** publishing, editing a published article and archiving one mark it
  ``queued``; the router then enqueues ``index_article`` after the commit (``needs_indexing``).
"""

import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update

from app.core.errors import ConflictError, NotFoundError
from app.core.ids import uuid7
from app.core.repository import TenantRepository
from app.modules.audit.recorder import record_audit
from app.modules.knowledge.models import KnowledgeArticle
from app.modules.tickets.errors import FieldError
from app.modules.tickets.models import TicketCategory

MANAGE = "kb.manage"


class StaleArticleError(ConflictError):
    def __init__(self) -> None:
        super().__init__("The article was changed by someone else. Reload it and try again.")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ArticleService(TenantRepository[KnowledgeArticle]):
    model = KnowledgeArticle

    def __init__(
        self,
        session: Any,
        context: Any,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        client_ip: str | None = None,
    ) -> None:
        super().__init__(session, context)
        self._clock = clock
        self._client_ip = client_ip

    @property
    def session(self) -> Any:
        return self._session

    @property
    def manages(self) -> bool:
        return self.context.has(MANAGE)

    def _visible(self) -> Any:
        statement = self._select()
        if not self.manages:
            statement = statement.where(KnowledgeArticle.status == "published")
        return statement

    # ----------------------------------------------------------------------------- reads

    async def page(
        self, *, status: str | None, query: str | None, limit: int, after: uuid.UUID | None
    ) -> tuple[Sequence[KnowledgeArticle], str | None]:
        statement = self._visible()
        if status is not None:
            statement = statement.where(KnowledgeArticle.status == status)
        if query:
            statement = statement.where(
                KnowledgeArticle.title.ilike(f"%{_escape_like(query)}%", escape="\\")
            )
        if after is not None:
            statement = statement.where(KnowledgeArticle.id < after)
        rows = await self._all(statement.order_by(KnowledgeArticle.id.desc()).limit(limit + 1))
        more = len(rows) > limit
        rows = rows[:limit]
        return rows, str(rows[-1].id) if more and rows else None

    async def counts(self) -> dict[str, int]:
        result = await self._session.execute(
            select(KnowledgeArticle.status, func.count())
            .where(KnowledgeArticle.organization_id == self.context.organization_id)
            .group_by(KnowledgeArticle.status)
        )
        found = {status: int(count) for status, count in result.all()}
        return {status: found.get(status, 0) for status in ("draft", "published", "archived")}

    async def get(self, article_id: uuid.UUID) -> KnowledgeArticle:
        article = await self._one_or_none(self._visible().where(KnowledgeArticle.id == article_id))
        if article is None:
            raise NotFoundError()
        return article

    # --------------------------------------------------------------------------- changes

    async def create(
        self, *, title: str, body: str, category_id: uuid.UUID | None
    ) -> KnowledgeArticle:
        await self._check_category(category_id)
        article = KnowledgeArticle(
            id=uuid7(),
            organization_id=self.context.organization_id,
            title=title,
            body_markdown=body,
            category_id=category_id,
            author_id=self.context.user_id,
            updated_by=self.context.user_id,
        )
        self._session.add(article)
        await self._session.flush()
        await self._session.refresh(article)
        return article

    async def update(
        self, article_id: uuid.UUID, version: int, changes: dict[str, Any]
    ) -> KnowledgeArticle:
        article = await self._locked(article_id, version)
        if "category_id" in changes:
            await self._check_category(changes["category_id"])
        changes = {k: v for k, v in changes.items() if getattr(article, k) != v}
        if not changes:
            return article
        if article.status == "published" and changes.keys() & {"title", "body_markdown"}:
            changes["index_status"] = "queued"
        return await self._apply(article, changes)

    async def publish(self, article_id: uuid.UUID, version: int) -> KnowledgeArticle:
        article = await self._locked(article_id, version)
        if article.status == "published":
            return article
        if not article.body_markdown.strip():
            raise ConflictError("An article needs a body before it can be published.")
        now = self._clock()
        article = await self._apply(
            article,
            {"status": "published", "published_at": now, "archived_at": None,
             "index_status": "queued"},
        )  # fmt: skip
        self._audit("kb.article_published", article)
        return article

    async def archive(self, article_id: uuid.UUID, version: int) -> KnowledgeArticle:
        article = await self._locked(article_id, version)
        if article.status == "archived":
            return article
        changes: dict[str, Any] = {"status": "archived", "archived_at": self._clock()}
        if article.index_status != "not_indexed":
            changes["index_status"] = "queued"  # the job removes its chunks
        article = await self._apply(article, changes)
        self._audit("kb.article_archived", article)
        return article

    async def _locked(self, article_id: uuid.UUID, version: int) -> KnowledgeArticle:
        article = await self._one_or_none(
            self._select().where(KnowledgeArticle.id == article_id).with_for_update()
        )
        if article is None:
            raise NotFoundError()
        if article.version != version:
            raise StaleArticleError()
        return article

    async def _apply(self, article: KnowledgeArticle, changes: dict[str, Any]) -> KnowledgeArticle:
        statement = (
            update(KnowledgeArticle)
            .where(
                KnowledgeArticle.organization_id == self.context.organization_id,
                KnowledgeArticle.id == article.id,
            )
            .values(**changes, updated_by=self.context.user_id)
            .returning(KnowledgeArticle)
            .execution_options(populate_existing=True, synchronize_session=False)
        )
        return (await self._session.execute(statement)).scalar_one()

    async def _check_category(self, category_id: uuid.UUID | None) -> None:
        if category_id is None:
            return
        found = await self._session.scalar(
            select(TicketCategory.id).where(
                TicketCategory.organization_id == self.context.organization_id,
                TicketCategory.id == category_id,
                TicketCategory.is_active.is_(True),
            )
        )
        if found is None:
            raise FieldError("category_id", "no such active category")

    def _audit(self, action: str, article: KnowledgeArticle) -> None:
        record_audit(
            self._session,
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            action=action,
            entity_type="knowledge_article",
            entity_id=article.id,
            client_ip=self._client_ip,
            now=self._clock(),
            version=article.version,
        )
