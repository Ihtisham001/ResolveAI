"""Hybrid knowledge base retrieval (P7-T2, AI_ML_STRATEGY §3.5): meaning + keywords, fused.

* **Meaning:** the query's vector (active embedder) against chunk vectors, pgvector cosine, top
  ``CANDIDATES`` (HNSW with iterative scan so the organisation filter cannot starve it).
* **Keywords:** Postgres full text (English) on heading path + text, top ``CANDIDATES`` by
  ``ts_rank_cd``: exact terms such as "30-day refund" still count. The query's words are
  **OR-ed** (any word may match; passages with more and closer matches rank higher). An AND of
  every word, as ``websearch_to_tsquery`` builds, almost never matches a whole question: the
  P7-T3 evaluation's first run found the right article for 3% of questions that way.
* **Fusion:** Reciprocal Rank Fusion, ``1 / (RRF_K + rank)`` summed over both lists.
* Only chunks of **published** articles at their **current version** from the **active** model
  are searched, always within the caller's organisation (RLS and an explicit filter).
* Without a usable embedder the search is keyword-only and says so (``mode``).
"""

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
from sqlalchemy import Text, and_, func, select, text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.modules.knowledge.models import KnowledgeArticle, KnowledgeChunk
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.similarity.service import load_embedder
from ml_runtime import ArtifactError
from ml_runtime.embed import Embedder

logger = get_logger("app.knowledge")

CANDIDATES = 20
RRF_K = 60
EF_SEARCH = 100


@dataclass
class Hit:
    chunk_id: uuid.UUID
    article_id: uuid.UUID
    score: float = 0.0
    vector_rank: int | None = None
    keyword_rank: int | None = None
    similarity: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)


class QueryEmbedder:
    """The active embedder for queries in the API process, loaded once per registry version."""

    def __init__(self, models_dir: Path | None = None) -> None:
        self._models_dir = models_dir
        self._loaded: tuple[uuid.UUID, Embedder] | None = None
        self._failed: uuid.UUID | None = None

    async def vector(self, session: AsyncSession, query: str) -> tuple[MlModel, list[float]] | None:
        row = await registry.active_model(session, "embedding")
        if row is None or row.id == self._failed:
            return None
        if self._loaded is None or self._loaded[0] != row.id:
            try:
                embedder = await anyio.to_thread.run_sync(load_embedder, row, self._models_dir)
            except ArtifactError as error:
                logger.warning("query_embedder_unavailable", error=str(error))
                self._failed = row.id
                return None
            self._loaded = (row.id, embedder)
        embedder = self._loaded[1]
        (vector,) = await anyio.to_thread.run_sync(embedder.embed, [query])
        return row, [float(x) for x in vector]


def _current(organization_id: uuid.UUID) -> Any:
    """Chunks of published articles at their current version (join condition + filters)."""
    return and_(
        KnowledgeArticle.organization_id == KnowledgeChunk.organization_id,
        KnowledgeArticle.id == KnowledgeChunk.article_id,
        KnowledgeArticle.version == KnowledgeChunk.article_version,
        KnowledgeArticle.status == "published",
        KnowledgeChunk.organization_id == organization_id,
    )


async def hybrid_search(
    session: AsyncSession,
    organization_id: uuid.UUID,
    query: str,
    embedded: tuple[MlModel, list[float]] | None,
    *,
    limit: int,
    use_keywords: bool = True,
) -> tuple[str, list[Hit]]:
    """(mode, hits best first). ``mode`` is ``hybrid`` or ``keyword_only``.

    ``use_keywords=False`` (meaning only) exists for the offline retrieval evaluation (P7-T3).
    """
    hits: dict[uuid.UUID, Hit] = {}

    if embedded is not None:
        model, vector = embedded
        distance = KnowledgeChunk.embedding.cosine_distance(vector)
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        await session.execute(text("SET LOCAL hnsw.ef_search = 100"))  # EF_SEARCH
        rows = (
            await session.execute(
                select(KnowledgeChunk.id, KnowledgeChunk.article_id, distance.label("d"))
                .join(KnowledgeArticle, _current(organization_id))
                .where(KnowledgeChunk.model_id == model.id)
                .order_by(distance)
                .limit(CANDIDATES)
            )
        ).all()
        ranked = sorted(rows, key=lambda r: (float(r.d), str(r.id)))
        for rank, row in enumerate(ranked, start=1):
            hit = hits.setdefault(row.id, Hit(row.id, row.article_id))
            hit.vector_rank, hit.similarity = rank, round(1.0 - float(row.d), 4)
            hit.score += 1.0 / (RRF_K + rank)

    if use_keywords or embedded is None:
        tsquery = func.replace(
            func.plainto_tsquery(text("'english'::regconfig"), query).cast(Text), " & ", " | "
        ).cast(TSQUERY)
        rank_expr = func.ts_rank_cd(KnowledgeChunk.content_tsv, tsquery)
        rows = (
            await session.execute(
                select(KnowledgeChunk.id, KnowledgeChunk.article_id, rank_expr.label("r"))
                .join(KnowledgeArticle, _current(organization_id))
                .where(KnowledgeChunk.content_tsv.op("@@")(tsquery))
                .order_by(rank_expr.desc(), KnowledgeChunk.id)
                .limit(CANDIDATES)
            )
        ).all()
        for rank, row in enumerate(rows, start=1):
            hit = hits.setdefault(row.id, Hit(row.id, row.article_id))
            hit.keyword_rank = rank
            hit.score += 1.0 / (RRF_K + rank)

    best = sorted(hits.values(), key=_order)[:limit]
    if best:
        details = {
            row.id: row
            for row in await session.execute(
                select(
                    KnowledgeChunk.id,
                    KnowledgeChunk.heading_path,
                    KnowledgeChunk.content,
                    KnowledgeArticle.title,
                    KnowledgeArticle.category_id,
                )
                .join(KnowledgeArticle, _current(organization_id))
                .where(KnowledgeChunk.id.in_([h.chunk_id for h in best]))
            )
        }
        for hit in best:
            row = details[hit.chunk_id]
            hit.detail = {
                "title": row.title,
                "category_id": row.category_id,
                "heading_path": row.heading_path,
                "content": row.content,
            }
    return ("hybrid" if embedded is not None else "keyword_only"), best


def _order(hit: Hit) -> tuple[float, int, int, str]:
    """Fused score first; equal scores prefer the better meaning rank, then the better keyword
    rank (ids only as a last resort), so the order does not depend on random ids."""
    missing = CANDIDATES + 1
    return (
        -hit.score,
        hit.vector_rank or missing,
        hit.keyword_rank or missing,
        str(hit.chunk_id),
    )


def best_per_article(hits: list[Hit], limit: int) -> list[Hit]:
    """The best hit of each article, best first (suggestions name articles, not pieces)."""
    seen: set[uuid.UUID] = set()
    out: list[Hit] = []
    for hit in hits:
        if hit.article_id not in seen:
            seen.add(hit.article_id)
            out.append(hit)
        if len(out) == limit:
            break
    return out
