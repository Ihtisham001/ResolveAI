"""Model registry (P5-T7): schema rules, app-role privileges, sync/activate, active model loading.

``sync`` reads each locked version's metadata.json, so these tests need the fetched models
(``python -m ml_runtime.fetch``); without them they skip, unless RESOLVEAI_REQUIRE_MODELS=1.
Registry rows are global, so every test removes the rows it committed.
"""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.database import Database
from app.modules.ml_models import service
from app.modules.ml_models.models import MlModel
from ml_runtime import Classifier, Sentiment, artifacts
from tests.integration.conftest import StackUrls, libpq_dsn
from tests.integration.security.registry import HARNESS_MODEL

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

INSUFFICIENT_PRIVILEGE = "42501"
LOCK = {spec.task: spec for spec in artifacts.read_lock()}


@pytest.fixture
def models_dir() -> Path:
    directory = artifacts.default_models_dir()
    try:
        for spec in LOCK.values():
            artifacts.check_files(spec, directory)
    except artifacts.ArtifactError as error:
        if os.environ.get("RESOLVEAI_REQUIRE_MODELS") == "1":
            raise
        pytest.skip(f"released models not fetched ({error})")
    return directory


@pytest.fixture
async def owner(urls: StackUrls, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(urls.owner_db)
    yield engine
    async with engine.begin() as conn:
        # The security harness's probe model is referenced by its stored analyses: keep it.
        await conn.execute(delete(MlModel).where(MlModel.name != HARNESS_MODEL))
    await engine.dispose()


@pytest.fixture
async def registered(owner: AsyncEngine, models_dir: Path) -> AsyncEngine:
    async with AsyncSession(owner) as session, session.begin():
        await service.sync(session, models_dir)
    return owner


@pytest.fixture
def app_conn(urls: StackUrls, migrated: None) -> Iterator[psycopg.Connection]:
    with psycopg.connect(libpq_dsn(urls.app_db), autocommit=True) as conn:
        yield conn


async def test_sync_registers_the_lock_and_activates_one_model_per_task(
    owner: AsyncEngine, models_dir: Path
) -> None:
    async with AsyncSession(owner) as session, session.begin():
        changes = await service.sync(session, models_dir)
    assert sorted(changes) == sorted(
        [f"registered {t} {s.version}" for t, s in LOCK.items()]
        + [f"activated {t} {s.version}" for t, s in LOCK.items()]
    )
    async with AsyncSession(owner) as session, session.begin():
        assert await service.sync(session, models_dir) == []  # idempotent
        for task, spec in LOCK.items():
            row = await service.active_model(session, task)
            assert row is not None
            assert (row.version, row.sha256) == (spec.version, spec.sha256[spec.model_file])
            assert row.artifact_uri == spec.url[spec.model_file]
            assert row.metrics == spec.metrics  # the reported evaluation, from the lock
            assert row.dataset_ref == spec.dataset_ref
            if spec.trained_here:
                assert row.training_config["preprocess_version"] == "1"
            else:  # the embedder: how the published model is used, pinned revision included
                assert row.training_config == spec.config


async def test_a_row_that_differs_from_the_lock_is_refused(
    registered: AsyncEngine, models_dir: Path
) -> None:
    version = LOCK["classification"].version
    async with AsyncSession(registered) as session:  # rolled back at the end
        await session.execute(
            update(MlModel).where(MlModel.version == version).values(sha256="0" * 64)
        )
        with pytest.raises(service.RegistryError, match="differs from the lock"):
            await service.sync(session, models_dir)
        with pytest.raises(service.RegistryError, match="differs from the lock"):
            await service.activate(session, version)
        await session.rollback()


async def test_activate_switches_the_task_and_only_accepts_locked_versions(
    registered: AsyncEngine,
) -> None:
    spec = LOCK["classification"]
    async with AsyncSession(registered) as session, session.begin():
        await session.execute(update(MlModel).values(is_active=False))
        other = MlModel(
            task="classification",
            name="other",
            version="clf-other-0",
            artifact_uri="https://example.invalid/clf-other-0",
            sha256="1" * 64,
            dataset_ref="test",
            is_active=True,
        )
        session.add(other)
        await session.flush()
        with pytest.raises(service.RegistryError, match=r"not in models\.lock\.json"):
            await service.activate(session, "clf-other-0")
        with pytest.raises(service.RegistryError, match=r"not in models\.lock\.json"):
            await service.activate(session, "no-such-version")
        row = await service.activate(session, spec.version)
        assert row.is_active
        actives = await session.scalars(
            select(MlModel.version).where(MlModel.task == "classification", MlModel.is_active)
        )
        assert list(actives) == [spec.version]


async def test_only_one_active_model_per_task(registered: AsyncEngine) -> None:
    async with AsyncSession(registered) as session:
        session.add(
            MlModel(
                task="sentiment",
                name="other",
                version="sent-other-0",
                artifact_uri="https://example.invalid/sent-other-0",
                sha256="2" * 64,
                dataset_ref="test",
                is_active=True,
            )
        )
        with pytest.raises(IntegrityError, match="uq_ml_models_one_active_per_task"):
            await session.flush()
        await session.rollback()


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO ml_models (id, task, name, version, artifact_uri, sha256, dataset_ref) "
        "VALUES (gen_random_uuid(), 'llm', 'x', 'x', 'https://x', repeat('a', 64), 'x')",
        "UPDATE ml_models SET is_active = NOT is_active",
        "DELETE FROM ml_models",
    ],
)
def test_app_role_can_read_but_never_change_the_registry(
    app_conn: psycopg.Connection, statement: str
) -> None:
    app_conn.execute("SELECT count(*) FROM ml_models")
    with pytest.raises(psycopg.Error) as caught:
        app_conn.execute(statement)
    assert caught.value.sqlstate == INSUFFICIENT_PRIVILEGE


async def test_app_role_loads_the_active_models_without_an_organisation(
    registered: AsyncEngine, database: Database, models_dir: Path
) -> None:
    async with database.sessionmaker() as session, session.begin():
        classification = await service.active_model(session, "classification")
        sentiment = await service.active_model(session, "sentiment")
    assert classification is not None and sentiment is not None
    clf = service.load_predictor(classification, models_dir)
    sent = service.load_predictor(sentiment, models_dir)
    assert isinstance(clf, Classifier) and isinstance(sent, Sentiment)
    prediction = clf.predict("I was charged twice for my order and want my money back")
    assert prediction is not None and prediction.label in clf.classes
    assert sent.predict("This is terrible, nothing works") is not None


async def test_a_row_for_another_model_file_is_not_loaded(
    registered: AsyncEngine, models_dir: Path
) -> None:
    async with AsyncSession(registered) as session:
        row = await service.active_model(session, "sentiment")
    assert row is not None
    row.sha256 = "3" * 64  # detached copy only; the database is unchanged
    with pytest.raises(artifacts.ArtifactError, match="differs from the lock"):
        service.load_predictor(row, models_dir)
