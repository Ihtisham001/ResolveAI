"""Ticket analysis (P5-T8): stored results, auto-apply rules, failures, sweeper, enqueue.

Uses the released models through the registry (``python -m ml_runtime.fetch``); without them the
model tests skip, unless RESOLVEAI_REQUIRE_MODELS=1. Registry rows are global: the fixture
registers them once and removes them, with this module's analyses, at the end.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.database import Database
from app.core.ids import uuid7
from app.main import create_app
from app.modules.ai_triage import jobs, queue, service
from app.modules.auth.tokens import AccessTokenService
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.worker.settings import WorkerSettings
from ml_runtime import Classifier, artifacts
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import Org, as_app, as_owner, create_org
from tests.integration.security.registry import HARNESS_MODEL, harness_model_id
from tests.integration.security.world import API, build_org, expect
from tests.integration.tickets import TICKET_CUSTOMER, create_ticket_rows, reference

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

REFUND = (
    "I want my money back",
    "I returned the jacket two weeks ago and I still have not received my refund. "
    "Please refund the full amount to my card.",
)
CREATED_ORGS: list[uuid.UUID] = []


def now() -> datetime:
    return datetime.now(UTC)


# ----------------------------------------------------------------------------- fixtures


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def models(urls: StackUrls, migrated: None) -> AsyncIterator[Path]:
    """Registered, active released models; cleaned up (with this module's analyses) at the end."""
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
    for org in CREATED_ORGS:  # analyses refer to the registry rows; owner, bound per organisation
        with as_owner(urls, org) as conn:
            conn.execute("DELETE FROM ticket_ai_analyses WHERE organization_id = %s", (org,))
    async with owner.begin() as conn:
        # The security harness's probe model is referenced by its stored analyses: keep it.
        await conn.execute(delete(MlModel).where(MlModel.name != HARNESS_MODEL))
    await owner.dispose()


@pytest.fixture
def org(urls: StackUrls, migrated: None) -> tuple[Org, dict[str, uuid.UUID]]:
    made = create_org(urls, "ai")
    CREATED_ORGS.append(made.id)
    return made, create_ticket_rows(urls, made)


def add_ticket(
    urls: StackUrls,
    org: tuple[Org, dict[str, uuid.UUID]],
    subject: str = REFUND[0],
    description: str = REFUND[1],
    *,
    categorised: bool = False,
) -> uuid.UUID:
    made, rows = org
    ticket = uuid7()
    with as_app(urls, made.id) as conn:
        conn.execute(
            "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, "
            "description, category_id, category_source) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                ticket, made.id, reference(), rows[TICKET_CUSTOMER], subject, description,
                rows["ticket_categories"] if categorised else None,
                "agent" if categorised else None,
            ),
        )  # fmt: skip
        # The defaults the signup service seeds, so the refund label has a category to apply.
        conn.execute(
            "INSERT INTO ticket_categories (id, organization_id, key, name, ml_label) "
            "VALUES (%s, %s, 'refund_requests', 'Refund Requests', 'refund_requests') "
            "ON CONFLICT DO NOTHING",
            (uuid7(), made.id),
        )
    return ticket


def set_settings(urls: StackUrls, org: Org, settings: str) -> None:
    with as_app(urls, org.id) as conn:
        conn.execute(
            "UPDATE organizations SET settings = %s::jsonb WHERE id = %s", (settings, org.id)
        )


async def analyse(
    db: Database, cache: service.ModelCache, org: Org, ticket: uuid.UUID, reason: str = "created"
) -> service.Outcome:
    return await service.analyse_ticket(
        db.sessionmaker, cache, org.id, ticket, reason=reason, clock=now
    )


def analyses(urls: StackUrls, org: Org, ticket: uuid.UUID) -> list[dict[str, Any]]:
    with as_app(urls, org.id) as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        return cur.execute(
            "SELECT * FROM ticket_ai_analyses WHERE ticket_id = %s ORDER BY created_at", (ticket,)
        ).fetchall()


def ticket_row(urls: StackUrls, org: Org, ticket: uuid.UUID) -> dict[str, Any]:
    with as_app(urls, org.id) as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        row = cur.execute("SELECT * FROM tickets WHERE id = %s", (ticket,)).fetchone()
        assert row is not None
        return row


def ai_events(urls: StackUrls, org: Org, ticket: uuid.UUID) -> list[tuple[Any, ...]]:
    with as_app(urls, org.id) as conn:
        return conn.execute(
            "SELECT actor_type, actor_user_id, event_type, to_value FROM ticket_events "
            "WHERE ticket_id = %s AND actor_type = 'ai'",
            (ticket,),
        ).fetchall()


# ----------------------------------------------------------------------- analysis results


async def test_analysis_is_stored_with_its_models_and_changes_nothing_by_default(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    ticket = add_ticket(urls, org)
    before = ticket_row(urls, made, ticket)
    cache = service.ModelCache(models)

    outcome = await analyse(database, cache, made, ticket)

    assert (outcome.result, outcome.status, outcome.applied_category_id) == (
        "analysed", "success", None,
    )  # fmt: skip
    [row] = analyses(urls, made, ticket)
    async with database.sessionmaker() as session:
        clf = await registry.active_model(session, "classification")
        sent = await registry.active_model(session, "sentiment")
    assert clf is not None and sent is not None
    assert (row["classifier_model_id"], row["sentiment_model_id"]) == (clf.id, sent.id)
    assert row["category_label"] == "refund_requests"
    assert row["category_top_k"][0]["label"] == "refund_requests"
    assert len(row["category_top_k"]) == 3
    assert row["needs_review"] is (row["category_confidence"] < 0.60)
    assert row["review_threshold"] == 0.60
    assert row["sentiment_label"] in {"negative", "neutral", "positive"}
    assert -1 <= row["sentiment_score"] <= 1
    assert (row["reason"], row["error"]) == ("created", None)
    after = ticket_row(urls, made, ticket)  # advisory: same category, version and updated_at
    assert {k: after[k] for k in ("category_id", "version", "updated_at")} == {
        k: before[k] for k in ("category_id", "version", "updated_at")
    }
    assert ai_events(urls, made, ticket) == []


async def test_a_ticket_is_analysed_once_unless_re_analysis_is_asked_for(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    ticket = add_ticket(urls, org)
    cache = service.ModelCache(models)
    assert (await analyse(database, cache, made, ticket)).result == "analysed"
    assert (await analyse(database, cache, made, ticket, "sweep")).result == "already_analysed"
    assert (await analyse(database, cache, made, ticket, "manual")).result == "analysed"
    assert [r["reason"] for r in analyses(urls, made, ticket)] == ["created", "manual"]


async def test_another_organisations_ticket_is_not_found(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    ticket = add_ticket(urls, org)
    other = create_org(urls, "ai-other")
    outcome = await analyse(database, service.ModelCache(models), other, ticket)
    assert outcome.result == "ticket_not_found"
    assert analyses(urls, made, ticket) == []


async def test_text_with_no_words_is_a_failed_analysis_without_labels(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    ticket = add_ticket(urls, org, "???", "https://example.com/order/123")
    outcome = await analyse(database, service.ModelCache(models), made, ticket)
    [row] = analyses(urls, made, ticket)
    assert (outcome.status, row["category_label"], row["sentiment_label"]) == (
        "failed", None, None,
    )  # fmt: skip
    assert row["error"] == "no prediction: no usable text or model"


class BrokenModel:
    classes_ = np.asarray(["refund_requests", "payment_issues"])

    def predict_proba(self, _rows: Any) -> Any:
        raise RuntimeError("secret ticket text must not be stored")


class BrokenCache(service.ModelCache):
    def __init__(self, row: MlModel) -> None:
        super().__init__()
        self._row = row

    async def active(self, sessionmaker: Any) -> dict[str, service.Loaded]:
        return {"classification": service.Loaded(self._row, Classifier(BrokenModel(), {}))}


async def test_a_prediction_error_is_stored_as_failed_with_only_the_error_class(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    ticket = add_ticket(urls, org)
    async with database.sessionmaker() as session:
        row = await registry.active_model(session, "classification")
    assert row is not None
    outcome = await analyse(database, BrokenCache(row), made, ticket)
    [stored] = analyses(urls, made, ticket)
    assert (outcome.status, stored["error"], stored["category_label"]) == (
        "failed", "RuntimeError", None,
    )  # fmt: skip


async def test_without_usable_models_nothing_is_stored_and_the_ticket_keeps_waiting(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]],
    tmp_path: Path,
) -> None:  # fmt: skip
    made, _ = org
    ticket = add_ticket(urls, org)
    outcome = await analyse(database, service.ModelCache(tmp_path), made, ticket)  # no files
    assert outcome.result == "models_unavailable"
    assert analyses(urls, made, ticket) == []


# ------------------------------------------------------------------------------ auto-apply


async def test_auto_apply_sets_an_empty_category_as_the_ai(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    set_settings(urls, made, '{"auto_apply_ai_category": true, "ai_confidence_threshold": 0.5}')
    ticket = add_ticket(urls, org)
    before = ticket_row(urls, made, ticket)

    outcome = await analyse(database, service.ModelCache(models), made, ticket)

    after = ticket_row(urls, made, ticket)
    assert outcome.applied_category_id is not None
    assert (after["category_id"], after["category_source"]) == (outcome.applied_category_id, "ai")
    assert after["version"] == before["version"] + 1
    [(actor, actor_user, kind, to_value)] = ai_events(urls, made, ticket)
    assert (actor, actor_user, kind) == ("ai", None, "category_changed")
    assert to_value == {"category_id": str(outcome.applied_category_id), "source": "ai"}


async def test_auto_apply_never_replaces_a_chosen_category(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, rows = org
    set_settings(urls, made, '{"auto_apply_ai_category": true, "ai_confidence_threshold": 0.5}')
    ticket = add_ticket(urls, org, categorised=True)
    outcome = await analyse(database, service.ModelCache(models), made, ticket)
    after = ticket_row(urls, made, ticket)
    assert outcome.applied_category_id is None
    assert (after["category_id"], after["category_source"]) == (rows["ticket_categories"], "agent")
    assert ai_events(urls, made, ticket) == []


async def test_auto_apply_skips_predictions_below_the_organisation_threshold(
    urls: StackUrls, models: Path, database: Database, org: tuple[Org, dict[str, uuid.UUID]]
) -> None:
    made, _ = org
    set_settings(urls, made, '{"auto_apply_ai_category": true, "ai_confidence_threshold": 0.99}')
    ticket = add_ticket(urls, org)
    outcome = await analyse(database, service.ModelCache(models), made, ticket)
    [row] = analyses(urls, made, ticket)
    assert (row["needs_review"], row["review_threshold"]) == (True, 0.99)
    assert outcome.applied_category_id is None
    assert ticket_row(urls, made, ticket)["category_id"] is None


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, 0.60),
        ({"ai_confidence_threshold": 0.8}, 0.8),
        ({"ai_confidence_threshold": 0.1}, 0.60),  # below the floor: default
        ({"ai_confidence_threshold": True}, 0.60),
        ({"ai_confidence_threshold": "0.9"}, 0.60),
    ],
)
def test_review_threshold_setting(settings: dict[str, Any], expected: float) -> None:
    assert service.review_threshold(settings) == expected


def test_auto_apply_is_off_unless_explicitly_true() -> None:
    assert not service.auto_apply_enabled({})
    assert not service.auto_apply_enabled({"auto_apply_ai_category": "true"})
    assert service.auto_apply_enabled({"auto_apply_ai_category": True})


# --------------------------------------------------------------------------------- sweeper


def test_sweeper_lookup_returns_only_recent_unanalysed_ids_across_organisations(
    urls: StackUrls, migrated: None
) -> None:
    start = now()
    first, second = create_org(urls, "sweep-a"), create_org(urls, "sweep-b")
    CREATED_ORGS.extend([first.id, second.id])
    rows_a, rows_b = create_ticket_rows(urls, first), create_ticket_rows(urls, second)
    window = (now() + timedelta(seconds=1), start - timedelta(seconds=1), 1000)
    with as_app(urls, None) as conn:  # no organisation bound: only the function can see them
        assert conn.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
        found = set(
            conn.execute(
                "SELECT organization_id, ticket_id FROM ai_unanalysed_tickets(%s, %s, %s)", window
            ).fetchall()
        )
        too_young = conn.execute(
            "SELECT count(*) FROM ai_unanalysed_tickets(%s, %s, 1000) WHERE ticket_id = %s",
            (start - timedelta(seconds=1), start - timedelta(days=1), rows_b["_spare_ticket"]),
        ).fetchone()
    # create_ticket_rows gave each "tickets" ticket an analysis row; the spare ones have none.
    assert {(first.id, rows_a["_spare_ticket"]), (second.id, rows_b["_spare_ticket"])} <= found
    assert (first.id, rows_a["tickets"]) not in found
    assert too_young == (0,)


async def test_sweep_job_queues_unanalysed_tickets(
    urls: StackUrls, migrated: None, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = create_org(urls, "sweep-job")
    CREATED_ORGS.append(made.id)
    rows = create_ticket_rows(urls, made)
    monkeypatch.setattr(jobs, "SWEEP_SETTLE", timedelta(seconds=-5))
    # A narrow window and the function's maximum limit: other tests' tickets made in the same
    # seconds must not push this one past the limit.
    monkeypatch.setattr(jobs, "SWEEP_WINDOW", timedelta(seconds=15))
    monkeypatch.setattr(jobs, "SWEEP_LIMIT", 1000)

    class Recorder:
        def __init__(self) -> None:
            self.calls: list[tuple[Any, ...]] = []

        async def enqueue_job(self, *args: Any, _job_id: str) -> object:
            self.calls.append((*args, _job_id))
            return object()

    recorder = Recorder()
    queued = await jobs.sweep_unanalysed({"db": database, "redis": recorder})
    spare = rows["_spare_ticket"]
    assert ("analyse_ticket", str(made.id), str(spare), "sweep", f"analyse_ticket:{spare}") in (
        recorder.calls
    )
    assert queued == len(recorder.calls)


# --------------------------------------------------------------------------------- enqueue


class FailingQueue:
    async def enqueue_job(self, *_args: Any, **_kwargs: Any) -> None:
        raise ConnectionError("redis is down")

    async def aclose(self) -> None:
        return None


async def test_enqueue_failure_is_reported_not_raised() -> None:
    ticket = uuid.uuid4()
    assert await queue.enqueue_analysis(FailingQueue(), uuid.uuid4(), ticket, reason="created") is (  # type: ignore[arg-type]
        False
    )
    assert await queue.enqueue_analysis(None, uuid.uuid4(), ticket, reason="created") is False


def test_worker_registers_the_analysis_job_and_the_sweeper() -> None:
    names = {getattr(f, "name", getattr(f, "__name__", None)) for f in WorkerSettings.functions}
    assert {"ping", "analyse_ticket"} <= names
    assert "cron:sweep_unanalysed" in [c.name for c in WorkerSettings.cron_jobs]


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
def use_queue(client: TestClient) -> Iterator[Any]:
    """Swap the app's job queue for one test; the real one is put back afterwards."""
    state = client.app.state  # type: ignore[attr-defined]
    original = state.queue
    yield lambda fake: setattr(state, "queue", fake)
    state.queue = original


def test_ticket_creation_queues_an_analysis_after_commit(
    client: TestClient, settings: Settings, use_queue: Any
) -> None:
    org = build_org(client, AccessTokenService(settings), "aiq")
    seen: list[tuple[Any, ...]] = []

    class Recorder:
        async def enqueue_job(self, *args: Any, _job_id: str) -> object:
            seen.append((*args, _job_id))
            return object()

    use_queue(Recorder())
    body = expect(
        client.post(
            f"{API}/portal/tickets",
            json={"subject": "Refund please", "description": "Refund my order now, thanks."},
            headers=org.customer.headers,
        ),
        201,
    )
    ticket_id = body["id"]
    assert seen == [
        ("analyse_ticket", str(org.id), ticket_id, "created", f"analyse_ticket:{ticket_id}"),
        ("embed_ticket", str(org.id), ticket_id, f"embed_ticket:{ticket_id}"),  # P6-T1
    ]


def test_ticket_creation_still_works_when_the_queue_is_down(
    client: TestClient, settings: Settings, use_queue: Any
) -> None:
    """Graceful degradation (Phase 5 DoD): Redis/worker down never blocks a customer."""
    org = build_org(client, AccessTokenService(settings), "aid")
    use_queue(FailingQueue())
    body = expect(
        client.post(
            f"{API}/portal/tickets",
            json={"subject": "Refund please", "description": "Refund my order now, thanks."},
            headers=org.customer.headers,
        ),
        201,
    )
    got = expect(client.get(f"{API}/tickets/{body['id']}", headers=org.admin.headers), 200)
    assert got["id"] == body["id"]


# ------------------------------------------------------------------------- API (PR D)


def _uuid(value: str) -> uuid.UUID:
    return uuid.UUID(value)


@pytest.fixture
def api_org(client: TestClient, settings: Settings) -> Any:
    made = build_org(client, AccessTokenService(settings), "aiapi")
    CREATED_ORGS.append(made.id)
    return made


def get_analysis(client: TestClient, org: Any, ticket: uuid.UUID, all_runs: bool = False) -> Any:
    query = "?all=true" if all_runs else ""
    return expect(
        client.get(f"{API}/tickets/{ticket}/ai-analysis{query}", headers=org.agent.headers), 200
    )


async def test_api_shows_pending_then_the_stored_analysis_with_the_org_category(
    client: TestClient, api_org: Any, models: Path, database: Database
) -> None:
    ticket = api_org.ticket_ids[0]
    assert get_analysis(client, api_org, ticket) == {
        "ticket_id": str(ticket),
        "state": "pending",
        "latest": None,
        "history": [],
        "priority": None,
    }

    cache = service.ModelCache(models)
    first = await service.analyse_ticket(
        database.sessionmaker, cache, api_org.id, ticket, reason="created", clock=now
    )
    await service.analyse_ticket(
        database.sessionmaker, cache, api_org.id, ticket, reason="manual", clock=now
    )

    body = get_analysis(client, api_org, ticket)
    latest = body["latest"]
    assert (body["state"], body["history"], latest["reason"]) == ("analysed", [], "manual")
    category = latest["category"]
    assert category["category"]["key"] == category["label"]  # default categories carry labels
    assert category["top_k"][0]["label"] == category["label"]
    lock = {spec.task: spec.version for spec in artifacts.read_lock()}
    assert latest["models"]["classification"]["version"] == lock["classification"]
    assert latest["models"]["sentiment"]["version"] == lock["sentiment"]
    assert latest["sentiment"]["label"] in {"negative", "neutral", "positive"}
    history = get_analysis(client, api_org, ticket, all_runs=True)["history"]
    assert [h["id"] for h in history] == [latest["id"], str(first.analysis_id)]


def test_rerun_queues_a_manual_analysis_once(
    client: TestClient, api_org: Any, use_queue: Any
) -> None:
    ticket = api_org.ticket_ids[0]
    seen: list[str] = []

    class OnceQueue:
        async def enqueue_job(self, *args: Any, _job_id: str) -> object | None:
            seen.append(args[3])
            return object() if len(seen) == 1 else None  # second: already queued

    use_queue(OnceQueue())
    path = f"{API}/tickets/{ticket}/ai-analysis/rerun"
    assert expect(client.post(path, headers=api_org.agent.headers), 202) == {"queued": True}
    assert expect(client.post(path, headers=api_org.agent.headers), 202) == {"queued": False}
    assert seen == ["manual", "manual"]
    assert client.post(f"{API}/tickets/{uuid.uuid4()}/ai-analysis/rerun",
                       headers=api_org.agent.headers).status_code == 404  # fmt: skip


async def test_apply_sets_the_suggested_category_as_ai_and_records_who_accepted_it(
    client: TestClient, api_org: Any, models: Path, database: Database, urls: StackUrls
) -> None:
    ticket = api_org.ticket_ids[0]
    outcome = await service.analyse_ticket(
        database.sessionmaker, service.ModelCache(models), api_org.id, ticket,
        reason="created", clock=now,
    )  # fmt: skip
    suggested = get_analysis(client, api_org, ticket)["latest"]["category"]["category"]
    path = f"{API}/tickets/{ticket}/ai-analysis/apply"
    body = {"analysis_id": str(outcome.analysis_id)}
    headers = {**api_org.agent.headers, "If-Match": '"1"'}

    applied = expect(client.post(path, json=body, headers=headers), 200)

    assert applied["category"]["id"] == suggested["id"]
    assert (applied["category_source"], applied["version"]) == ("ai", 2)
    with as_app(urls, api_org.id) as conn:
        event = conn.execute(
            "SELECT actor_type, actor_user_id, to_value, metadata FROM ticket_events "
            "WHERE ticket_id = %s AND event_type = 'category_changed'",
            (ticket,),
        ).fetchone()
    assert event is not None
    assert (event[0], event[1]) == ("user", api_org.agent.user_id)
    assert event[2] == {"category_id": suggested["id"], "source": "ai"}
    assert event[3] == {"analysis_id": str(outcome.analysis_id), "accepted_suggestion": True}
    # The old version is now stale; another ticket's analysis id is not found.
    assert client.post(path, json=body, headers=headers).status_code == 409
    other = api_org.ticket_ids[1]
    assert client.post(f"{API}/tickets/{other}/ai-analysis/apply", json=body,
                       headers=headers).status_code == 404  # fmt: skip


async def test_apply_refuses_an_analysis_without_a_category(
    client: TestClient, api_org: Any, models: Path, database: Database, urls: StackUrls
) -> None:
    ticket = api_org.ticket_ids[0]
    analysis = uuid7()
    with as_app(urls, api_org.id) as conn:
        conn.execute(
            "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
            "error, latency_ms) VALUES (%s, %s, %s, 'created', 'failed', 'no text', 0)",
            (analysis, api_org.id, ticket),
        )
    response = client.post(
        f"{API}/tickets/{ticket}/ai-analysis/apply",
        json={"analysis_id": str(analysis)},
        headers={**api_org.agent.headers, "If-Match": '"1"'},
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["body", "analysis_id"]


def test_ai_settings_default_change_and_validation(client: TestClient, api_org: Any) -> None:
    path, admin = f"{API}/ai-settings", api_org.admin.headers
    duplicates = {"duplicate_suggestions_enabled": True, "duplicate_threshold": 0.95}  # P6-T3
    assert expect(client.get(path, headers=admin), 200) == {
        "auto_apply_ai_category": False, "ai_confidence_threshold": 0.6, **duplicates,
    }  # fmt: skip
    changed = expect(client.patch(path, json={"auto_apply_ai_category": True}, headers=admin), 200)
    assert changed == {"auto_apply_ai_category": True, "ai_confidence_threshold": 0.6,
                       **duplicates}  # fmt: skip
    changed = expect(client.patch(path, json={"ai_confidence_threshold": 0.75}, headers=admin), 200)
    assert changed == {"auto_apply_ai_category": True, "ai_confidence_threshold": 0.75,
                       **duplicates}  # fmt: skip
    for bad in ({}, {"ai_confidence_threshold": 0.3}, {"ai_confidence_threshold": 1.0},
                {"auto_apply_ai_category": None}, {"other": 1}):  # fmt: skip
        assert client.patch(path, json=bad, headers=admin).status_code == 422, bad
    assert client.get(path, headers=api_org.agent.headers).status_code == 403


# ------------------------------------------------------------------- priority (P6-T4)

HACKED = ("Account hacked", "Someone hacked my account and I cannot access it. Urgent!")


def stored_analysis(urls: StackUrls, org: Any, ticket: uuid.UUID, *, category: str,
                    polarity: float) -> uuid.UUID:  # fmt: skip
    """An analysis row as the worker stores it (no models needed)."""
    analysis, model = uuid7(), harness_model_id()
    with as_app(urls, org.id) as conn:
        conn.execute(
            "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
            "category_label, category_confidence, category_top_k, needs_review, "
            "classifier_model_id, sentiment_label, sentiment_score, sentiment_confidence, "
            "sentiment_model_id, latency_ms) VALUES (%s, %s, %s, 'created', 'success', %s, 0.9, "
            "%s::jsonb, false, %s, 'negative', %s, 0.8, %s, 3)",
            (analysis, org.id, ticket, category,
             f'[{{"label": "{category}", "probability": 0.9}}]', model, polarity, model),
        )  # fmt: skip
    return analysis


def portal_ticket(client: TestClient, org: Any, text: tuple[str, str]) -> uuid.UUID:
    body = expect(
        client.post(f"{API}/portal/tickets", json={"subject": text[0], "description": text[1]},
                    headers=org.customer.headers),
        201,
    )  # fmt: skip
    return _uuid(body["id"])


def test_priority_recommendation_lists_every_reason(
    client: TestClient, api_org: Any, urls: StackUrls
) -> None:
    ticket = portal_ticket(client, api_org, HACKED)
    assert get_analysis(client, api_org, ticket)["priority"] is None  # not analysed yet
    analysis = stored_analysis(urls, api_org, ticket, category="account_access", polarity=-0.8)
    with as_app(urls, api_org.id) as conn:
        row = conn.execute(
            "SELECT count(*) FROM tickets t, tickets me WHERE me.id = %s AND t.id <> me.id "
            "AND t.customer_id = me.customer_id AND t.created_at < me.created_at "
            "AND t.created_at >= me.created_at - interval '7 days'",
            (ticket,),
        ).fetchone()
    assert row is not None
    repeat = int(row[0])

    priority = get_analysis(client, api_org, ticket)["priority"]

    reasons = {r["code"]: (r["points"], r["detail"]) for r in priority["reasons"]}
    assert reasons["category"] == (30, "account_access")
    assert reasons["security"] == (40, "hacked")
    assert reasons["urgency"] == (15, "urgent, cannot access")
    assert reasons["sentiment"] == (8, "-0.80")
    assert reasons.get("repeat_contacts", (0, "0"))[0] == min(24, 8 * repeat)
    assert priority["score"] == sum(points for points, _ in reasons.values())
    assert (priority["level"], priority["analysis_id"]) == ("critical", str(analysis))
    assert priority["rules_version"] == "priority-rules-v1"
    assert any("not embedded" in note for note in priority["notes"])


def test_apply_priority_needs_the_level_the_agent_saw_and_records_the_reasons(
    client: TestClient, api_org: Any, urls: StackUrls
) -> None:
    ticket = portal_ticket(client, api_org, HACKED)
    path = f"{API}/tickets/{ticket}/ai-analysis/apply-priority"
    headers = {**api_org.agent.headers, "If-Match": '"1"'}
    assert (
        client.post(
            path, json={"analysis_id": str(uuid7()), "level": "high"}, headers=headers
        ).status_code
        == 404
    )  # fmt: skip  (not analysed)
    old = stored_analysis(urls, api_org, ticket, category="account_access", polarity=-0.8)
    analysis = stored_analysis(urls, api_org, ticket, category="general_enquiries", polarity=0.0)
    level = get_analysis(client, api_org, ticket)["priority"]["level"]
    other_level = "low" if level != "low" else "high"

    stale_level = client.post(
        path, json={"analysis_id": str(analysis), "level": other_level}, headers=headers
    )
    assert stale_level.status_code == 409
    stale_analysis = client.post(path, json={"analysis_id": str(old), "level": level},
                                 headers=headers)  # fmt: skip
    assert stale_analysis.status_code == 409

    applied = expect(
        client.post(path, json={"analysis_id": str(analysis), "level": level}, headers=headers), 200
    )
    assert (applied["priority"], applied["priority_source"], applied["version"]) == (level, "ai", 2)
    with as_app(urls, api_org.id) as conn:
        event = conn.execute(
            "SELECT actor_user_id, from_value, to_value, metadata FROM ticket_events "
            "WHERE ticket_id = %s AND event_type = 'priority_changed'",
            (ticket,),
        ).fetchone()
    assert event is not None
    actor, before, after, metadata = event
    assert actor == api_org.agent.user_id
    assert (before, after) == ({"priority": "medium", "source": "default"},
                               {"priority": level, "source": "ai"})  # fmt: skip
    assert metadata["accepted_suggestion"] is True
    assert metadata["analysis_id"] == str(analysis)
    assert metadata["rules_version"] == "priority-rules-v1"
    assert {r["code"] for r in metadata["reasons"]} >= {"urgency", "security"}
    # The version moved on; customers cannot apply anything.
    assert client.post(path, json={"analysis_id": str(analysis), "level": level},
                       headers=headers).status_code == 409  # fmt: skip
    customer = {**api_org.customer.headers, "If-Match": '"2"'}
    response = client.post(
        path, json={"analysis_id": str(analysis), "level": level}, headers=customer
    )
    assert response.status_code == 403


async def test_inline_backend_analyses_a_new_ticket_without_a_worker(
    settings: Settings, models: Path, urls: StackUrls
) -> None:
    """Lite profile (P13): no Redis, no worker; the API process runs the analysis job itself."""
    inline = settings.model_copy(
        update={"job_backend": "inline", "redis_url": "redis://unused:1/0"}
    )
    with TestClient(
        create_app(inline), base_url="https://testserver", raise_server_exceptions=False
    ) as client:
        org = build_org(client, AccessTokenService(inline), "aiinline")
        CREATED_ORGS.append(org.id)
        body = expect(
            client.post(
                f"{API}/portal/tickets",
                json={"subject": "Refund please", "description": "Refund my order now, thanks."},
                headers=org.customer.headers,
            ),
            201,
        )
        ticket = uuid.UUID(body["id"])

        def statuses() -> list[str]:
            with as_app(urls, org.id) as conn:
                rows = conn.execute(
                    "SELECT status FROM ticket_ai_analyses WHERE ticket_id = %s", (ticket,)
                ).fetchall()
            return [row[0] for row in rows]

        for _ in range(150):  # up to 30 s: the job runs in the app's own event loop
            if statuses():
                break
            await anyio.sleep(0.2)
        assert statuses() == ["success"]
        assert client.get("/health/ready").json()["checks"].keys() == {"database"}
    # The inline queue also embedded the ticket (closed with the app above); the module's cleanup
    # removes only analyses before the models, so the embeddings go here.
    with as_owner(urls, org.id) as conn:
        conn.execute("DELETE FROM ticket_embeddings WHERE organization_id = %s", (org.id,))
