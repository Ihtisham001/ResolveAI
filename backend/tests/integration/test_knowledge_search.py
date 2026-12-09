"""Knowledge base indexing and hybrid search (P7-T2) with the fetched embedder.

Without the released models the tests skip, unless RESOLVEAI_REQUIRE_MODELS=1. Registry rows are
global: the fixture registers them once and removes them, with this module's chunks, at the end.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.database import Database
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from app.modules.knowledge import indexing
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.similarity.service import EmbedderCache
from app.worker.settings import WorkerSettings
from ml_runtime import artifacts
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, as_owner
from tests.integration.security.registry import HARNESS_MODEL
from tests.integration.security.world import API, build_org, expect

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CREATED_ORGS: list[uuid.UUID] = []
REFUNDS = (
    "Refund policy",
    "## Refunds\n\nWe refund the full price within 30 days of delivery. The money reaches your "
    "card in 5 to 10 working days.\n\n## Damaged items\n\nSend a photo and we replace it free.",
)
SHIPPING = (
    "Shipping times",
    "## Delivery\n\nStandard delivery takes 3 to 5 working days. Express arrives the next day "
    "when ordered before noon.",
)


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def models(urls: StackUrls, migrated: None) -> AsyncIterator[Path]:
    directory = artifacts.default_models_dir()
    try:
        for spec in artifacts.read_lock():
            artifacts.check_files(spec, directory)
    except artifacts.ArtifactError as error:
        if os.environ.get("RESOLVEAI_REQUIRE_MODELS") == "1":
            raise
        pytest.skip(f"released models not fetched ({error})")
    owner = create_async_engine(urls.owner_db)
    async with AsyncSession(owner) as session, session.begin():
        await registry.sync(session, directory)
    yield directory
    for org in CREATED_ORGS:  # chunks reference ml_models rows
        with as_owner(urls, org) as conn:
            conn.execute("DELETE FROM knowledge_chunks WHERE organization_id = %s", (org,))
            conn.execute("DELETE FROM ticket_embeddings WHERE organization_id = %s", (org,))
    async with owner.begin() as conn:
        await conn.execute(delete(MlModel).where(MlModel.name != HARNESS_MODEL))
    await owner.dispose()


@pytest.fixture(scope="module")
def settings(urls: StackUrls, migrated: None) -> Settings:
    return auth_settings(
        database_url=urls.app_db, redis_url=urls.redis, auth_rate_limit_per_minute=100_000
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(settings), base_url="https://testserver", raise_server_exceptions=False
    ) as test:
        yield test


@pytest.fixture
def org(client: TestClient, settings: Settings) -> Any:
    made = build_org(client, AccessTokenService(settings), "kbs")
    CREATED_ORGS.append(made.id)
    return made


def write(client: TestClient, org: Any, text: tuple[str, str], *, publish: bool = True) -> Any:
    article = expect(
        client.post(
            f"{API}/kb/articles",
            json={"title": text[0], "body_markdown": text[1]},
            headers=org.admin.headers,
        ),
        201,
    )
    if publish:
        article = expect(
            client.post(
                f"{API}/kb/articles/{article['id']}/publish",
                headers={**org.admin.headers, "If-Match": f'"{article["version"]}"'},
            ),
            200,
        )
    return article


async def index(database: Database, models: Path, org: Any, article: Any) -> str:
    cache = EmbedderCache(models)
    return await indexing.index_article(
        database.sessionmaker, cache, org.id, uuid.UUID(article["id"])
    )


def chunks(urls: StackUrls, org: Any, article_id: str) -> list[tuple[Any, ...]]:
    with as_app(urls, org.id) as conn:
        return conn.execute(
            "SELECT article_version, chunk_index, heading_path, token_count FROM knowledge_chunks "
            "WHERE article_id = %s ORDER BY chunk_index",
            (uuid.UUID(article_id),),
        ).fetchall()


def get(client: TestClient, org: Any, article: Any) -> Any:
    return expect(client.get(f"{API}/kb/articles/{article['id']}", headers=org.admin.headers), 200)


def search(client: TestClient, org: Any, q: str, **params: Any) -> Any:
    return expect(
        client.get(f"{API}/kb/search", params={"q": q, **params}, headers=org.agent.headers), 200
    )


async def test_publish_queues_then_indexing_stores_chunks_without_bumping_the_version(
    client: TestClient, org: Any, database: Database, models: Path, urls: StackUrls
) -> None:
    article = write(client, org, REFUNDS)
    assert (article["index_status"], article["version"]) == ("queued", 2)

    assert await index(database, models, org, article) == "indexed"
    stored = chunks(urls, org, article["id"])
    assert [(v, i, path) for v, i, path, _ in stored] == [
        (2, 0, "Refunds"),
        (2, 1, "Damaged items"),
    ]
    assert all(0 < tokens <= 256 for *_, tokens in stored)
    after = get(client, org, article)
    assert (after["index_status"], after["version"]) == ("indexed", 2)  # If-Match still valid
    assert await index(database, models, org, article) == "already_indexed"


async def test_editing_reindexes_and_archiving_removes_from_search(
    client: TestClient, org: Any, database: Database, models: Path, urls: StackUrls
) -> None:
    article = write(client, org, REFUNDS)
    await index(database, models, org, article)
    edited = expect(
        client.patch(
            f"{API}/kb/articles/{article['id']}",
            json={"body_markdown": "## Refunds\n\nRefunds within 14 days only."},
            headers={**org.admin.headers, "If-Match": '"2"'},
        ),
        200,
    )
    assert (edited["index_status"], edited["version"]) == ("queued", 3)
    # Until re-indexed, the old version's chunks are not searched.
    assert search(client, org, "refund")["results"] == []
    await index(database, models, org, edited)
    assert [(v, path) for v, _, path, _ in chunks(urls, org, article["id"])] == [(3, "Refunds")]
    assert search(client, org, "refund")["results"][0]["snippet"] == "Refunds within 14 days only."

    archived = expect(
        client.delete(
            f"{API}/kb/articles/{article['id']}",
            headers={**org.admin.headers, "If-Match": '"3"'},
        ),
        200,
    )
    assert archived["index_status"] == "queued"
    assert await index(database, models, org, archived) == "unindexed"
    assert chunks(urls, org, article["id"]) == []
    assert get(client, org, article)["index_status"] == "not_indexed"


async def test_hybrid_search_finds_by_meaning_and_by_keywords_within_the_organisation(
    client: TestClient, settings: Settings, org: Any, database: Database, models: Path
) -> None:
    refunds, shipping = write(client, org, REFUNDS), write(client, org, SHIPPING)
    draft = write(client, org, ("Secret draft", "## Refunds\n\nInternal refund rules."),
                  publish=False)  # fmt: skip
    other = build_org(client, AccessTokenService(settings), "kbx")
    CREATED_ORGS.append(other.id)
    foreign = write(client, other, REFUNDS)
    for owner, article in ((org, refunds), (org, shipping), (other, foreign)):
        await index(database, models, owner, article)
    assert await index(database, models, org, draft) == "unindexed"

    meaning = search(client, org, "how long until I get my money back")
    assert meaning["mode"] == "hybrid"
    top = meaning["results"][0]
    assert (top["article"]["id"], top["heading_path"]) == (refunds["id"], "Refunds")
    assert "meaning" in top["matched_by"] and top["similarity"] > 0
    ids = {r["article"]["id"] for r in meaning["results"]}
    assert foreign["id"] not in ids and draft["id"] not in ids

    keywords = search(client, org, "express noon")
    assert keywords["results"][0]["article"]["id"] == shipping["id"]
    assert "keywords" in keywords["results"][0]["matched_by"]
    assert len(search(client, org, "delivery", limit=1)["results"]) == 1
    assert client.get(f"{API}/kb/search", params={"q": "x"},
                      headers=org.agent.headers).status_code == 422  # fmt: skip


async def test_without_an_embedder_search_is_keyword_only(
    client: TestClient, org: Any, database: Database, models: Path
) -> None:
    await index(database, models, org, write(client, org, SHIPPING))
    state = client.app.state  # type: ignore[attr-defined]
    original = state.query_embedder

    class NoEmbedder:
        async def vector(self, session: Any, query: str) -> None:
            return None

    state.query_embedder = NoEmbedder()
    try:
        body = search(client, org, "express delivery")
    finally:
        state.query_embedder = original
    assert body["mode"] == "keyword_only"
    assert body["results"][0]["matched_by"] == ["keywords"]


async def test_ticket_suggestions_name_the_best_article_once(
    client: TestClient, org: Any, database: Database, models: Path
) -> None:
    refunds, shipping = write(client, org, REFUNDS), write(client, org, SHIPPING)
    for article in (refunds, shipping):
        await index(database, models, org, article)
    ticket = expect(
        client.post(
            f"{API}/portal/tickets",
            json={"subject": "Where is my refund?",
                  "description": "I sent the jacket back and want my money returned."},
            headers=org.customer.headers,
        ),
        201,
    )  # fmt: skip
    body = expect(
        client.get(f"{API}/tickets/{ticket['id']}/kb-suggestions", headers=org.agent.headers), 200
    )
    assert body["ticket_id"] == ticket["id"]
    ids = [r["article"]["id"] for r in body["results"]]
    assert ids[0] == refunds["id"] and len(ids) == len(set(ids))
    assert client.get(f"{API}/tickets/{uuid.uuid4()}/kb-suggestions",
                      headers=org.agent.headers).status_code == 404  # fmt: skip
    assert client.get(f"{API}/tickets/{ticket['id']}/kb-suggestions",
                      headers=org.customer.headers).status_code == 403  # fmt: skip


async def test_sweeper_lookup_finds_stale_and_unpublished_indexes(
    client: TestClient, org: Any, database: Database, models: Path, urls: StackUrls
) -> None:
    indexed = write(client, org, REFUNDS)
    await index(database, models, org, indexed)
    waiting = write(client, org, SHIPPING)  # published, never indexed
    leftover = write(client, org, ("Old", "## Old\n\nGone soon."))
    await index(database, models, org, leftover)
    with as_app(urls, org.id) as conn:  # archived behind the API's back: chunks remain
        conn.execute(
            "UPDATE knowledge_articles SET status = 'archived', archived_at = now() WHERE id = %s",
            (uuid.UUID(leftover["id"]),),
        )
    with as_app(urls, None) as conn:
        found = {
            row[1] for row in conn.execute("SELECT * FROM kb_articles_to_index(1000)").fetchall()
        }
    assert uuid.UUID(waiting["id"]) in found and uuid.UUID(leftover["id"]) in found
    assert uuid.UUID(indexed["id"]) not in found


def test_publishing_queues_indexing_after_commit(client: TestClient, org: Any) -> None:
    seen: list[tuple[Any, ...]] = []

    class Recorder:
        async def enqueue_job(self, *args: Any, _job_id: str) -> object:
            seen.append((*args, _job_id))
            return object()

    state = client.app.state  # type: ignore[attr-defined]
    original, state.queue = state.queue, Recorder()
    try:
        draft = write(client, org, SHIPPING, publish=False)
        assert seen == []  # a draft is not indexed
        published = write(client, org, REFUNDS)
    finally:
        state.queue = original
    assert seen == [
        ("index_article", str(org.id), published["id"], f"index_article:{published['id']}")
    ]
    assert draft["index_status"] == "not_indexed"


def test_worker_registers_indexing_and_its_sweeper() -> None:
    names = {getattr(f, "name", getattr(f, "__name__", None)) for f in WorkerSettings.functions}
    assert "index_article" in names
    assert "cron:sweep_unindexed" in [c.name for c in WorkerSettings.cron_jobs]
