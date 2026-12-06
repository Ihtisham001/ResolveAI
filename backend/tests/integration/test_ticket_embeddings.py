"""Ticket embeddings (P6-T1): stored vectors, model changes, isolation, sweeper, enqueue.

Uses the fetched embedder through the registry (``python -m ml_runtime.fetch``); without it the
model tests skip, unless RESOLVEAI_REQUIRE_MODELS=1. Registry rows are global: the fixture
registers them once and removes them, with this module's embeddings, at the end.
"""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.database import Database
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.similarity import jobs, queue, service
from ml_runtime import artifacts
from ml_runtime.embed import Embedder
from tests.integration.conftest import StackUrls
from tests.integration.identity import Org, as_app, as_owner, create_org
from tests.integration.security.registry import HARNESS_MODEL, harness_model_id
from tests.integration.tickets import SPARE_TICKET, create_ticket_rows

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CREATED_ORGS: list[uuid.UUID] = []


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def embedder_dir(urls: StackUrls, migrated: None) -> AsyncIterator[Path]:
    """Registered, active released models; cleaned up (with this module's embeddings) at the end."""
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
    for org in CREATED_ORGS:  # the app role cannot delete embeddings; owner, bound per org
        with as_owner(urls, org) as conn:
            conn.execute("DELETE FROM ticket_embeddings WHERE organization_id = %s", (org,))
    async with owner.begin() as conn:
        await conn.execute(delete(MlModel).where(MlModel.name != HARNESS_MODEL))
    await owner.dispose()


@pytest.fixture
def org(urls: StackUrls, migrated: None) -> tuple[Org, dict[str, uuid.UUID]]:
    made = create_org(urls, "emb")
    CREATED_ORGS.append(made.id)
    return made, create_ticket_rows(urls, made)


def stored(urls: StackUrls, org: Org, ticket: uuid.UUID) -> tuple[Any, ...] | None:
    with as_app(urls, org.id) as conn:
        return conn.execute(
            "SELECT model_id, embedding::text, vector_norm(embedding), created_at, updated_at "
            "FROM ticket_embeddings WHERE ticket_id = %s",
            (ticket,),
        ).fetchone()


def active_embedding_id(urls: StackUrls) -> uuid.UUID:
    with as_app(urls, None) as conn:
        row = conn.execute(
            "SELECT id FROM ml_models WHERE task = 'embedding' AND is_active"
        ).fetchone()
    assert row is not None
    model_id: uuid.UUID = row[0]
    return model_id


def subject_and_description(urls: StackUrls, org: Org, ticket: uuid.UUID) -> tuple[str, str]:
    with as_app(urls, org.id) as conn:
        row = conn.execute(
            "SELECT subject, description FROM tickets WHERE id = %s", (ticket,)
        ).fetchone()
    assert row is not None
    return row[0], row[1]


# --------------------------------------------------------------------------------- job


async def test_ticket_gets_the_active_embedders_unit_vector_once(
    urls: StackUrls, database: Database, embedder_dir: Path, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, rows = org
    ticket = rows[SPARE_TICKET]
    cache = service.EmbedderCache(embedder_dir)
    assert await service.embed_ticket(database.sessionmaker, cache, made.id, ticket) == "embedded"
    row = stored(urls, made, ticket)
    assert row is not None
    model_id, text, norm, _, _ = row
    assert model_id == active_embedding_id(urls)
    assert norm == pytest.approx(1.0, abs=1e-5)
    # The vector of exactly subject + description (ticket_text), by the lock's embedder.
    subject, description = subject_and_description(urls, made, ticket)
    (expected,) = Embedder.load(embedder_dir).embed([f"{subject}\n{description}"])
    np.testing.assert_allclose(
        np.array(text.strip("[]").split(","), dtype=np.float32), expected, rtol=0, atol=1e-6
    )
    again = await service.embed_ticket(database.sessionmaker, cache, made.id, ticket)
    assert again == "already_embedded"


async def test_a_row_from_an_inactive_model_is_replaced(
    urls: StackUrls, database: Database, embedder_dir: Path, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, rows = org
    ticket = rows["tickets"]  # create_ticket_rows stored it with the harness's inactive model
    before = stored(urls, made, ticket)
    assert before is not None and before[0] == harness_model_id()
    cache = service.EmbedderCache(embedder_dir)
    assert await service.embed_ticket(database.sessionmaker, cache, made.id, ticket) == "embedded"
    after = stored(urls, made, ticket)
    assert after is not None
    assert after[0] == active_embedding_id(urls)
    assert after[1] != before[1]
    assert after[3] == before[3] and after[4] > before[4]  # same row, updated


async def test_another_organisations_ticket_is_not_found(
    urls: StackUrls, database: Database, embedder_dir: Path, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, rows = org
    other = create_org(urls, "emb-other")
    CREATED_ORGS.append(other.id)
    cache = service.EmbedderCache(embedder_dir)
    outcome = await service.embed_ticket(database.sessionmaker, cache, other.id, rows[SPARE_TICKET])
    assert outcome == "ticket_not_found"
    assert stored(urls, made, rows[SPARE_TICKET]) is None


async def test_without_a_loadable_embedder_nothing_is_stored(
    urls: StackUrls,
    database: Database,
    embedder_dir: Path,
    org: tuple[Org, dict[str, uuid.UUID]],
    tmp_path: Path,
) -> None:
    made, rows = org
    cache = service.EmbedderCache(tmp_path)  # the active row's files are not here
    outcome = await service.embed_ticket(database.sessionmaker, cache, made.id, rows[SPARE_TICKET])
    assert outcome == "model_unavailable"
    assert stored(urls, made, rows[SPARE_TICKET]) is None


# --------------------------------------------------------------------------------- sweeper


def now() -> datetime:
    return datetime.now(UTC)


def test_sweeper_lookup_returns_ids_without_an_active_model_embedding(
    urls: StackUrls, embedder_dir: Path, migrated: None
) -> None:
    start = now()
    first, second = create_org(urls, "esweep-a"), create_org(urls, "esweep-b")
    CREATED_ORGS.extend([first.id, second.id])
    rows_a, rows_b = create_ticket_rows(urls, first), create_ticket_rows(urls, second)
    with as_app(urls, None) as conn:  # no organisation bound: only the function can see them
        assert conn.execute("SELECT count(*) FROM ticket_embeddings").fetchone() == (0,)
        found = set(
            conn.execute(
                "SELECT organization_id, ticket_id FROM ai_unembedded_tickets(%s, 1000)",
                (now() + timedelta(seconds=1),),
            ).fetchall()
        )
        too_young = conn.execute(
            "SELECT count(*) FROM ai_unembedded_tickets(%s, 1000) WHERE ticket_id = %s",
            (start - timedelta(seconds=1), rows_b[SPARE_TICKET]),
        ).fetchone()
    # "tickets" rows hold the harness's inactive model's vector: they count as not embedded.
    assert {
        (first.id, rows_a[SPARE_TICKET]),
        (first.id, rows_a["tickets"]),
        (second.id, rows_b[SPARE_TICKET]),
    } <= found
    assert too_young == (0,)


async def test_sweep_job_queues_unembedded_tickets_but_not_embedded_ones(
    urls: StackUrls,
    database: Database,
    embedder_dir: Path,
    org: tuple[Org, dict[str, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made, rows = org
    cache = service.EmbedderCache(embedder_dir)
    await service.embed_ticket(database.sessionmaker, cache, made.id, rows["tickets"])
    monkeypatch.setattr(jobs, "SWEEP_SETTLE", timedelta(seconds=-5))
    monkeypatch.setattr(jobs, "SWEEP_LIMIT", 1000)  # newest first: this test's tickets lead

    class Recorder:
        def __init__(self) -> None:
            self.calls: list[tuple[Any, ...]] = []

        async def enqueue_job(self, *args: Any, _job_id: str) -> object:
            self.calls.append((*args, _job_id))
            return object()

    recorder = Recorder()
    queued = await jobs.sweep_unembedded({"db": database, "redis": recorder})
    spare, done = rows[SPARE_TICKET], rows["tickets"]
    assert ("embed_ticket", str(made.id), str(spare), f"embed_ticket:{spare}") in recorder.calls
    assert all(call[2] != str(done) for call in recorder.calls)
    assert queued == len(recorder.calls)


# --------------------------------------------------------------------------------- enqueue


class FailingQueue:
    async def enqueue_job(self, *_args: Any, **_kwargs: Any) -> None:
        raise ConnectionError("redis is down")


async def test_enqueue_failure_is_reported_not_raised() -> None:
    ticket = uuid.uuid4()
    assert await queue.enqueue_embedding(FailingQueue(), uuid.uuid4(), ticket) is False  # type: ignore[arg-type]
    assert await queue.enqueue_embedding(None, uuid.uuid4(), ticket) is False
