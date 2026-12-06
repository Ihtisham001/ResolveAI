"""Index a knowledge base article for search (P7-T2, FR-6.2). Runs in the worker.

Each run is one transaction bound to the article's organisation (RLS), with the article row
locked so two runs for one article take turns.

* **Published:** chunk the body (``chunking``), embed each chunk with the registry's active
  embedder, replace the article's chunks, set ``index_status = indexed``. Already indexed for this
  version and model: nothing to do.
* **Draft or archived:** remove its chunks (it must not be found), ``index_status = not_indexed``.
* **No embedder:** nothing changes; the article stays ``queued`` and the sweeper retries.
* **Failure:** ``index_status = failed`` (the error class is logged, never the text).
"""

import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import bind_tenant
from app.modules.knowledge.chunking import MAX_TOKENS, chunk_markdown
from app.modules.knowledge.models import KnowledgeArticle, KnowledgeChunk
from app.modules.similarity.service import EmbedderCache

logger = get_logger("app.knowledge")


async def index_article(
    sessionmaker: async_sessionmaker[AsyncSession],
    cache: EmbedderCache,
    organization_id: uuid.UUID,
    article_id: uuid.UUID,
) -> str:
    """indexed | already_indexed | unindexed | article_not_found | model_unavailable | failed"""
    try:
        return await _index(sessionmaker, cache, organization_id, article_id)
    except Exception as error:
        logger.warning("indexing_failed", article_id=str(article_id), error=type(error).__name__)
        async with sessionmaker() as session:
            bind_tenant(session, organization_id)
            async with session.begin():
                await session.execute(
                    update(KnowledgeArticle)
                    .where(
                        KnowledgeArticle.organization_id == organization_id,
                        KnowledgeArticle.id == article_id,
                    )
                    .values(index_status="failed")
                )
        return "failed"


async def _index(
    sessionmaker: async_sessionmaker[AsyncSession],
    cache: EmbedderCache,
    organization_id: uuid.UUID,
    article_id: uuid.UUID,
) -> str:
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        async with session.begin():
            article = await session.scalar(
                select(KnowledgeArticle)
                .where(
                    KnowledgeArticle.organization_id == organization_id,
                    KnowledgeArticle.id == article_id,
                )
                .with_for_update()
            )
            if article is None:
                return "article_not_found"
            where_mine = (
                KnowledgeChunk.organization_id == organization_id,
                KnowledgeChunk.article_id == article_id,
            )
            if article.status != "published":
                await session.execute(delete(KnowledgeChunk).where(*where_mine))
                await _set_status(session, article, "not_indexed")
                logger.info("article_unindexed", article_id=str(article_id))
                return "unindexed"

            active = await cache.active(sessionmaker)
            if active is None:
                logger.warning("indexing_waiting_for_model", article_id=str(article_id))
                return "model_unavailable"
            current = (
                await session.execute(
                    select(KnowledgeChunk.article_version, KnowledgeChunk.model_id)
                    .where(*where_mine)
                    .distinct()
                )
            ).all()
            if current == [(article.version, active.row.id)]:
                await _set_status(session, article, "indexed")
                return "already_indexed"

            embedder = active.embedder
            chunks = chunk_markdown(
                article.body_markdown,
                count=embedder.count_tokens,
                max_tokens=min(MAX_TOKENS, embedder.info.max_seq_length - 40),
            )
            vectors = embedder.embed([c.embedding_text(article.title) for c in chunks])
            await session.execute(delete(KnowledgeChunk).where(*where_mine))
            session.add_all(
                KnowledgeChunk(
                    id=uuid7(),
                    organization_id=organization_id,
                    article_id=article_id,
                    article_version=article.version,
                    chunk_index=chunk.index,
                    heading_path=chunk.heading_path,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    embedding=[float(x) for x in vector],
                    model_id=active.row.id,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            )
            await _set_status(session, article, "indexed")
            logger.info(
                "article_indexed", article_id=str(article_id), chunks=len(chunks),
                model=active.row.version,
            )  # fmt: skip
            return "indexed"


async def _set_status(session: AsyncSession, article: KnowledgeArticle, status: str) -> None:
    if article.index_status != status:
        await session.execute(
            update(KnowledgeArticle)
            .where(
                KnowledgeArticle.organization_id == article.organization_id,
                KnowledgeArticle.id == article.id,
            )
            .values(index_status=status)
        )
