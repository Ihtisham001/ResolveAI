"""Knowledge base article routes (P7-T1, FR-6.1, API_DESIGN "Knowledge base & RAG").

Reading needs ``kb.read`` (agents see published articles only); creating and changing needs
``kb.manage``. Changes need ``If-Match`` with the article's version (its ``ETag``).
"""

import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select

from app.core.pagination import Page, PageParams, page_params
from app.modules.auth.dependencies import Auth, ClientIp, CurrentContext, TenantDb, require
from app.modules.knowledge.models import KnowledgeArticle
from app.modules.knowledge.schemas import (
    Article,
    ArticleCounts,
    ArticleStatus,
    ArticleSummary,
    CreateArticle,
    UpdateArticle,
)
from app.modules.knowledge.service import ArticleService
from app.modules.tickets.models import TicketCategory
from app.modules.tickets.router import ExpectedVersion
from app.modules.tickets.schemas import CategoryRef, UserRef
from app.modules.users.models import User

router = APIRouter(tags=["knowledge"])

READ = require("kb.read")
MANAGE = require("kb.manage")


def get_service(db: TenantDb, context: CurrentContext, auth: Auth, ip: ClientIp) -> ArticleService:
    return ArticleService(db, context, clock=auth.now, client_ip=ip)


Service = Annotated[ArticleService, Depends(get_service)]
Paging = Annotated[PageParams, Depends(page_params)]


async def _refs(
    service: ArticleService, articles: Sequence[KnowledgeArticle]
) -> tuple[dict[uuid.UUID, CategoryRef], dict[uuid.UUID, UserRef]]:
    session, org = service.session, service.context.organization_id
    categories: dict[uuid.UUID, CategoryRef] = {}
    category_ids = {a.category_id for a in articles if a.category_id is not None}
    if category_ids:
        for c in await session.scalars(
            select(TicketCategory).where(
                TicketCategory.organization_id == org, TicketCategory.id.in_(category_ids)
            )
        ):
            categories[c.id] = CategoryRef(id=c.id, key=c.key, name=c.name)
    users: dict[uuid.UUID, UserRef] = {}
    user_ids = {a.author_id for a in articles} | {a.updated_by for a in articles}
    if user_ids:
        for row in await session.execute(
            select(User.id, User.full_name).where(
                User.organization_id == org, User.id.in_(user_ids)
            )
        ):
            users[row.id] = UserRef(id=row.id, full_name=row.full_name)
    return categories, users


def _summary(
    a: KnowledgeArticle, categories: dict[uuid.UUID, CategoryRef], users: dict[uuid.UUID, UserRef]
) -> dict[str, object]:
    return {
        "id": a.id,
        "title": a.title,
        "status": a.status,
        "category": categories.get(a.category_id) if a.category_id else None,
        "index_status": a.index_status,
        "version": a.version,
        "published_at": a.published_at,
        "updated_at": a.updated_at,
        "updated_by": users.get(a.updated_by),
    }


async def _article(service: ArticleService, a: KnowledgeArticle, response: Response) -> Article:
    categories, users = await _refs(service, [a])
    response.headers["ETag"] = f'"{a.version}"'
    return Article(
        **_summary(a, categories, users),
        body_markdown=a.body_markdown,
        author=users.get(a.author_id),
        archived_at=a.archived_at,
        created_at=a.created_at,
    )


@router.get(
    "/kb/articles",
    response_model=Page[ArticleSummary],
    dependencies=[READ],
    summary="Articles, newest first (kb.read: published only)",
)
async def list_articles(
    service: Service,
    paging: Paging,
    status_filter: Annotated[ArticleStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
) -> Page[ArticleSummary]:
    rows, cursor = await service.page(
        status=status_filter, query=q.strip() if q else None, limit=paging.limit, after=paging.after
    )
    categories, users = await _refs(service, rows)
    return Page[ArticleSummary](
        items=[ArticleSummary(**_summary(a, categories, users)) for a in rows], next_cursor=cursor
    )


@router.get(
    "/kb/article-counts",
    response_model=ArticleCounts,
    dependencies=[MANAGE],
    summary="How many articles are in each state",
)
async def article_counts(service: Service) -> ArticleCounts:
    return ArticleCounts(**await service.counts())


@router.post(
    "/kb/articles",
    response_model=Article,
    status_code=status.HTTP_201_CREATED,
    dependencies=[MANAGE],
    summary="Create a draft article",
)
async def create_article(body: CreateArticle, service: Service, response: Response) -> Article:
    article = await service.create(
        title=body.title, body=body.body_markdown, category_id=body.category_id
    )
    return await _article(service, article, response)


@router.get(
    "/kb/articles/{article_id}",
    response_model=Article,
    dependencies=[READ],
    summary="An article (ETag: its version)",
)
async def get_article(article_id: uuid.UUID, service: Service, response: Response) -> Article:
    return await _article(service, await service.get(article_id), response)


@router.patch(
    "/kb/articles/{article_id}",
    response_model=Article,
    dependencies=[MANAGE],
    summary="Edit an article (If-Match required)",
)
async def update_article(
    article_id: uuid.UUID,
    body: UpdateArticle,
    version: ExpectedVersion,
    service: Service,
    response: Response,
) -> Article:
    changes = body.model_dump(include=body.model_fields_set)
    return await _article(service, await service.update(article_id, version, changes), response)


@router.post(
    "/kb/articles/{article_id}/publish",
    response_model=Article,
    dependencies=[MANAGE],
    summary="Publish an article (If-Match required)",
)
async def publish_article(
    article_id: uuid.UUID, version: ExpectedVersion, service: Service, response: Response
) -> Article:
    return await _article(service, await service.publish(article_id, version), response)


@router.delete(
    "/kb/articles/{article_id}",
    response_model=Article,
    dependencies=[MANAGE],
    summary="Archive an article (If-Match required; nothing is deleted)",
)
async def archive_article(
    article_id: uuid.UUID, version: ExpectedVersion, service: Service, response: Response
) -> Article:
    return await _article(service, await service.archive(article_id, version), response)
