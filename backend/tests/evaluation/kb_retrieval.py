"""Retrieval evaluation of the knowledge base search (P7-T3) on the demo KB. Writes ml/reports/rag/.

    infra/scripts/kb-eval.sh
    (sources infra/scripts/test-env.sh, then: uv run python -m tests.evaluation.kb_retrieval)

The shipped pipeline end to end, against the isolated test database: the demo articles
(``ml/demo_kb/articles``) are stored in a fresh organisation, indexed by the worker's
``index_article`` with the registry's active embedder, and every question goes through the same
``hybrid_search`` the API uses: hybrid (as shipped), meaning only, and keywords only.

Protocol, fixed before the first run (owner's decisions, 2026-12-07):

* The articles and questions are **synthetic and self-authored** for a fictional store; questions
  were written before any retrieval run and are never changed in response to results.
* Relevance: the article(s) a question names in ``expected``. Article-level ranking (the best
  passage of each article). Metrics: recall@1/3/5 (an expected article in the top k), MRR@10.
* Split: dev or test by the parity of the first byte of sha256(question id). Everything is
  reported for both; the only thing *chosen* is the sufficiency threshold, on dev only.
* Sufficiency threshold (for the reply assistant, P7-T4): the top passage's cosine similarity
  below which the assistant says it lacks information. Chosen on dev in-scope vs out-of-scope
  questions: the value with the highest balanced accuracy (ties: the lower value), then applied
  unchanged to test.
* 95% intervals: 1,000 bootstrap resamples of questions, seed 42.
"""

import asyncio
import hashlib
import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.database import Database
from app.core.tenancy import bind_tenant
from app.modules.knowledge import indexing
from app.modules.knowledge.search import QueryEmbedder, best_per_article, hybrid_search
from app.modules.ml_models import service as registry
from app.modules.similarity.service import EmbedderCache
from ml_runtime import artifacts
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, as_owner, create_org

REPO = Path(__file__).resolve().parents[3]
KB_DIR = REPO / "ml" / "demo_kb"
OUT = REPO / "ml" / "reports" / "rag"
MODES = ("hybrid", "meaning_only", "keywords_only")
KS = (1, 3, 5)
DEPTH = 10
BOOTSTRAP = 1000
SEED = 42
_FRONT = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
# Changes made after a run, with what that run showed (its full output: retrieval-run1.json).
HISTORY = [
    {
        "run": 1,
        "observed": "keywords only: test recall@5 0.030 (the AND of every word in a question "
        "almost never matched); hybrid therefore equal to meaning only (test MRR 0.929)",
        "change": "keyword retrieval OR-s the question's words (plainto_tsquery with & -> |) "
        "instead of websearch_to_tsquery's AND; nothing else changed (same questions, threshold "
        "rule, chunks and model)",
        "caveat": "made after seeing run 1 on both halves",
    },
    {
        "run": 2,
        "observed": "a rerun moved one deep dev rank (dev hybrid MRR 0.9008 vs 0.8993): equal "
        "fused scores were ordered by randomly generated ids",
        "change": "equal fused scores prefer the better meaning rank, then the better keyword "
        "rank; results are now repeatable",
        "caveat": "made after seeing run 2 on both halves",
    },
]


def load_articles(directory: Path = KB_DIR / "articles") -> list[dict[str, str]]:
    articles = []
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        match = _FRONT.match(text)
        if match is None:
            raise ValueError(f"{path.name}: no front matter")
        meta = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        articles.append({"slug": path.stem, "title": meta["title"], "body": text[match.end() :]})
    return articles


def load_questions(path: Path = KB_DIR / "questions.jsonl") -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    for row in rows:
        row["split"] = split_of(row["id"])
    return rows


def split_of(identifier: str) -> str:
    return "dev" if hashlib.sha256(identifier.encode()).digest()[0] % 2 == 0 else "test"


def first_hit_rank(ranked: list[str], expected: list[str]) -> int | None:
    for rank, slug in enumerate(ranked[:DEPTH], start=1):
        if slug in expected:
            return rank
    return None


def retrieval_metrics(ranks: list[int | None]) -> dict[str, float]:
    out = {f"recall@{k}": float(np.mean([r is not None and r <= k for r in ranks])) for k in KS}
    out["mrr@10"] = float(np.mean([1.0 / r if r else 0.0 for r in ranks]))
    return out


def bootstrap(ranks: list[int | None]) -> dict[str, list[float]]:
    rng = np.random.default_rng(SEED)
    draws: dict[str, list[float]] = {}
    for _ in range(BOOTSTRAP):
        sample = [ranks[i] for i in rng.integers(0, len(ranks), len(ranks))]
        for key, value in retrieval_metrics(sample).items():
            draws.setdefault(key, []).append(value)
    return {
        k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] for k, v in draws.items()
    }


def choose_threshold(in_scope: list[float], out_scope: list[float]) -> dict[str, float]:
    """Highest balanced accuracy of "answer if top similarity >= t" on dev (ties: lower t)."""
    candidates = sorted(set(in_scope) | set(out_scope))
    best: dict[str, float] | None = None
    for t in candidates:
        tpr = float(np.mean([s >= t for s in in_scope]))  # in-scope answered
        tnr = float(np.mean([s < t for s in out_scope]))  # out-of-scope declined
        score = (tpr + tnr) / 2
        if best is None or score > best["balanced_accuracy"]:
            best = {"threshold": round(t, 4), "balanced_accuracy": score}
    assert best is not None
    return best


def abstention(in_scope: list[float], out_scope: list[float], t: float) -> dict[str, float]:
    declined_out = sum(s < t for s in out_scope)
    declined_in = sum(s < t for s in in_scope)
    declined = declined_out + declined_in
    return {
        "in_scope_answered": float(np.mean([s >= t for s in in_scope])),
        "out_of_scope_declined": float(np.mean([s < t for s in out_scope])),
        "decline_precision": declined_out / declined if declined else float("nan"),
        "in_scope": len(in_scope),
        "out_of_scope": len(out_scope),
    }


async def setup_demo_kb(
    urls: StackUrls, database: Database, directory: Path
) -> tuple[Any, dict[uuid.UUID, str], list[int], list[int]]:
    """A fresh organisation with the demo articles published and indexed by ``index_article``.

    Returns (organisation, article id -> slug, chunks per article, tokens per chunk). The caller
    removes the organisation's chunks afterwards (they reference ``ml_models`` rows)."""
    org = create_org(urls, "kbeval")
    slugs: dict[uuid.UUID, str] = {}
    with as_app(urls, org.id) as conn:
        for article in load_articles():
            article_id = uuid.uuid4()
            slugs[article_id] = article["slug"]
            conn.execute(
                "INSERT INTO knowledge_articles (id, organization_id, title, body_markdown, "
                "status, published_at, author_id, updated_by) "
                "VALUES (%s, %s, %s, %s, 'published', now(), %s, %s)",
                (article_id, org.id, article["title"], article["body"], org.admin_id, org.admin_id),
            )
    cache = EmbedderCache(directory)
    for article_id in slugs:
        outcome = await indexing.index_article(database.sessionmaker, cache, org.id, article_id)
        if outcome != "indexed":
            raise RuntimeError(f"{slugs[article_id]}: {outcome}")
    with as_app(urls, org.id) as conn:
        chunk_counts = [r[0] for r in conn.execute(
            "SELECT count(*) FROM knowledge_chunks GROUP BY article_id").fetchall()]  # fmt: skip
        tokens = [r[0] for r in conn.execute("SELECT token_count FROM knowledge_chunks").fetchall()]
    return org, slugs, chunk_counts, tokens


async def sync_models(urls: StackUrls) -> Path:
    directory = artifacts.default_models_dir()
    for spec in artifacts.read_lock():
        artifacts.check_files(spec, directory)
    owner = create_async_engine(urls.owner_db)
    async with AsyncSession(owner) as session, session.begin():
        await registry.sync(session, directory)
    await owner.dispose()
    return directory


def stack_urls() -> StackUrls | None:
    names = ("RESOLVEAI_TEST_DATABASE_URL", "RESOLVEAI_TEST_MIGRATION_DATABASE_URL",
             "RESOLVEAI_TEST_REDIS_URL")  # fmt: skip
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        print(f"{', '.join(missing)} not set: source infra/scripts/test-env.sh first")
        return None
    urls = StackUrls(*(os.environ[n] for n in names))
    if not urls.app_db.rsplit("/", 1)[-1].split("?")[0].endswith("_test"):
        print("refusing to run against a non-test database")
        return None
    return urls


async def _run(urls: StackUrls) -> dict[str, Any]:
    directory = await sync_models(urls)
    database = Database(urls.app_db)
    org, slugs, chunk_counts, tokens = await setup_demo_kb(urls, database, directory)
    articles, questions = load_articles(), load_questions()

    embedder = QueryEmbedder(directory)
    per_question: list[dict[str, Any]] = []
    try:
        for question in questions:
            row: dict[str, Any] = {k: question[k] for k in ("id", "split", "in_scope", "expected")}
            async with database.sessionmaker() as session:
                bind_tenant(session, org.id)
                async with session.begin():
                    embedded = await embedder.vector(session, question["question"])
                    assert embedded is not None, "the embedder must be available"
                    for mode in MODES:
                        _, hits = await hybrid_search(
                            session, org.id, question["question"],
                            None if mode == "keywords_only" else embedded,
                            limit=DEPTH * 4, use_keywords=mode != "meaning_only",
                        )  # fmt: skip
                        ranked = [slugs[h.article_id] for h in best_per_article(hits, DEPTH)]
                        row[mode] = first_hit_rank(ranked, question["expected"])
                        if mode == "hybrid":
                            scores = [h.similarity for h in hits if h.similarity is not None]
                            row["top_similarity"] = max(scores, default=0.0)
            per_question.append(row)
    finally:
        with as_owner(urls, org.id) as conn:  # chunks reference ml_models rows
            conn.execute("DELETE FROM knowledge_chunks WHERE organization_id = %s", (org.id,))
        await database.dispose()

    results: dict[str, Any] = {}
    for split in ("dev", "test", "all"):
        rows = [r for r in per_question if r["in_scope"] and split in (r["split"], "all")]
        results[split] = {
            mode: {**retrieval_metrics([r[mode] for r in rows]),
                   "ci95": bootstrap([r[mode] for r in rows]) if split == "test" else {}}
            for mode in MODES
        }  # fmt: skip
        results[split]["questions"] = len(rows)

    def top(split: str, in_scope: bool) -> list[float]:
        return [r["top_similarity"] for r in per_question
                if r["split"] == split and r["in_scope"] == in_scope]  # fmt: skip

    chosen = choose_threshold(top("dev", True), top("dev", False))
    sufficiency = {
        "rule": "highest balanced accuracy on dev (ties: lower threshold)",
        "chosen_on": "dev",
        **chosen,
        "dev": abstention(top("dev", True), top("dev", False), chosen["threshold"]),
        "test": abstention(top("test", True), top("test", False), chosen["threshold"]),
    }  # fmt: skip
    misses = [
        {"id": r["id"], "split": r["split"], "expected": r["expected"], "hybrid_rank": r["hybrid"]}
        for r in per_question
        if r["in_scope"] and (r["hybrid"] is None or r["hybrid"] > 5)
    ]
    return {
        "task": "P7-T3",
        "generated": datetime.now(UTC).date().isoformat(),
        "kb": {
            "articles": len(articles),
            "chunks": int(sum(chunk_counts)),
            "chunks_per_article": {"min": min(chunk_counts), "max": max(chunk_counts)},
            "chunk_tokens": {"median": float(np.median(tokens)), "max": int(max(tokens))},
        },
        "questions": {
            "in_scope": sum(q["in_scope"] for q in questions),
            "out_of_scope": sum(not q["in_scope"] for q in questions),
            "by_split": {s: sum(q["split"] == s for q in questions) for s in ("dev", "test")},
            "multi_answer": sum(len(q["expected"]) > 1 for q in questions),
        },
        "embedder": {s.task: s.version for s in artifacts.read_lock()}["embedding"],
        "protocol": {"depth": DEPTH, "ks": list(KS), "bootstrap": BOOTSTRAP, "seed": SEED},
        "results": results,
        "sufficiency": sufficiency,
        "hybrid_misses": misses,
        "history": HISTORY,
    }


def main() -> int:
    from tests.evaluation.kb_report import write

    urls = stack_urls()
    if urls is None:
        return 2
    result = asyncio.run(_run(urls))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "retrieval.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write(result, OUT)
    test = result["results"]["test"]["hybrid"]
    print(
        f"test hybrid recall@5 {test['recall@5']:.3f}, MRR {test['mrr@10']:.3f}; "
        f"sufficiency threshold {result['sufficiency']['threshold']}; wrote {OUT}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
