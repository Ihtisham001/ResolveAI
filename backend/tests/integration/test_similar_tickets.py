"""Similar tickets and ticket links (P6-T3): ranking, isolation, thresholds, decisions, events.

Uses the fetched embedder through the registry (``python -m ml_runtime.fetch``); without it the
model tests skip, unless RESOLVEAI_REQUIRE_MODELS=1. Registry rows are global: the fixture
registers them once and removes them, with this module's embeddings, at the end.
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
from app.core.ids import uuid7
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.similarity import service
from ml_runtime import artifacts
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, as_owner
from tests.integration.security.registry import HARNESS_MODEL, harness_model_id
from tests.integration.security.world import API, build_org, expect
from tests.integration.tickets import reference

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CREATED_ORGS: list[uuid.UUID] = []
DOUBLE_CHARGE = (
    "Charged twice for one order",
    "My card was charged twice for the same order yesterday. Please refund the second payment.",
)
DOUBLE_CHARGE_AGAIN = (
    "Double charge on my card",
    "I was billed two times for a single order. Can you refund the duplicate payment?",
)
PASSWORD = (
    "Cannot log in",
    "The password reset email never arrives, so I cannot sign in to my account.",
)


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
async def embedder_dir(urls: StackUrls, migrated: None) -> AsyncIterator[Path]:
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


def new_org(client: TestClient, settings: Settings, label: str) -> Any:
    made = build_org(client, AccessTokenService(settings), label)
    CREATED_ORGS.append(made.id)
    return made


def ticket(client: TestClient, org: Any, text: tuple[str, str]) -> uuid.UUID:
    body = expect(
        client.post(
            f"{API}/portal/tickets",
            json={"subject": text[0], "description": text[1]},
            headers=org.customer.headers,
        ),
        201,
    )
    return uuid.UUID(body["id"])


async def embed(database: Database, models: Path, org: Any, *tickets: uuid.UUID) -> None:
    cache = service.EmbedderCache(models)
    for ticket_id in tickets:
        outcome = await service.embed_ticket(database.sessionmaker, cache, org.id, ticket_id)
        assert outcome == "embedded"


def similar(client: TestClient, org: Any, ticket_id: uuid.UUID, **params: Any) -> Any:
    return expect(
        client.get(f"{API}/tickets/{ticket_id}/similar", params=params,
                   headers=org.agent.headers),
        200,
    )  # fmt: skip


def set_ai(client: TestClient, org: Any, **changes: Any) -> Any:
    return expect(client.patch(f"{API}/ai-settings", json=changes, headers=org.admin.headers), 200)


def link(client: TestClient, org: Any, ticket_id: uuid.UUID, target: uuid.UUID,
         path: str = "links", **extra: Any) -> Any:  # fmt: skip
    return client.post(
        f"{API}/tickets/{ticket_id}/{path}",
        json={"target_ticket_id": str(target), **extra},
        headers=org.agent.headers,
    )


def links_of(client: TestClient, org: Any, ticket_id: uuid.UUID) -> list[Any]:
    response = client.get(f"{API}/tickets/{ticket_id}/links", headers=org.agent.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ticket_id"] == str(ticket_id)
    items: list[Any] = body["items"]
    return items


def events(urls: StackUrls, org: Any, ticket_id: uuid.UUID) -> list[tuple[Any, ...]]:
    with as_app(urls, org.id) as conn:
        return conn.execute(
            "SELECT event_type, actor_user_id, metadata FROM ticket_events WHERE ticket_id = %s "
            "AND event_type IN ('ticket_linked', 'ticket_unlinked', "
            "'duplicate_suggestion_rejected') ORDER BY created_at, id",
            (ticket_id,),
        ).fetchall()


# ------------------------------------------------------------------------- similar tickets


async def test_similar_is_pending_until_embedded_then_ranks_same_org_tickets(
    client: TestClient, settings: Settings, database: Database, embedder_dir: Path
) -> None:
    org = new_org(client, settings, "sim")
    other_org = new_org(client, settings, "simx")
    a = ticket(client, org, DOUBLE_CHARGE)
    b = ticket(client, org, DOUBLE_CHARGE_AGAIN)
    c = ticket(client, org, PASSWORD)
    foreign = ticket(client, other_org, DOUBLE_CHARGE)  # identical text, other organisation

    pending = similar(client, org, a)
    assert (pending["state"], pending["items"]) == ("pending", [])
    assert pending["model"]["name"]  # the active embedder

    await embed(database, embedder_dir, org, a, b, c)
    await embed(database, embedder_dir, other_org, foreign)
    body = similar(client, org, a)

    assert body["state"] == "ready"
    assert (body["duplicate_threshold"], body["suggestions_enabled"]) == (0.95, True)
    ids = [item["ticket"]["id"] for item in body["items"]]
    assert str(a) not in ids and str(foreign) not in ids
    assert set(ids) <= {str(t) for t in org.ticket_ids} | {str(b), str(c)}
    assert ids.index(str(b)) < ids.index(str(c))  # the paraphrase ranks above the other intent
    scores = [item["similarity"] for item in body["items"]]
    assert scores == sorted(scores, reverse=True) and all(-1 <= s <= 1 for s in scores)
    assert len(body["items"]) <= 5
    assert len(similar(client, org, a, limit=1)["items"]) == 1
    assert client.get(f"{API}/tickets/{a}/similar", params={"limit": 11},
                      headers=org.agent.headers).status_code == 422  # fmt: skip
    # Another organisation's caller cannot see the ticket at all.
    assert client.get(f"{API}/tickets/{a}/similar",
                      headers=other_org.agent.headers).status_code == 404  # fmt: skip


async def test_possible_duplicates_follow_the_organisation_threshold_and_switch(
    client: TestClient, settings: Settings, database: Database, embedder_dir: Path
) -> None:
    org = new_org(client, settings, "simt")
    a = ticket(client, org, DOUBLE_CHARGE)
    b = ticket(client, org, DOUBLE_CHARGE)  # same text: similarity 1.0
    await embed(database, embedder_dir, org, a, b)

    def flagged() -> dict[str, bool]:
        return {
            i["ticket"]["id"]: i["possible_duplicate"] for i in similar(client, org, a)["items"]
        }

    assert flagged()[str(b)] is True
    set_ai(client, org, duplicate_suggestions_enabled=False)
    assert flagged()[str(b)] is False
    set_ai(client, org, duplicate_suggestions_enabled=True, duplicate_threshold=0.99)
    item = next(i for i in similar(client, org, a)["items"] if i["ticket"]["id"] == str(b))
    assert item["similarity"] >= 0.99 and item["possible_duplicate"] is True


# -------------------------------------------------------------------------------- links


async def test_confirming_a_duplicate_links_both_tickets_and_changes_neither(
    client: TestClient, settings: Settings, database: Database, embedder_dir: Path,
    urls: StackUrls,
) -> None:  # fmt: skip
    org = new_org(client, settings, "lnk")
    a = ticket(client, org, DOUBLE_CHARGE)
    b = ticket(client, org, DOUBLE_CHARGE)
    await embed(database, embedder_dir, org, a, b)
    before = expect(client.get(f"{API}/tickets/{b}", headers=org.admin.headers), 200)

    made = expect(link(client, org, a, b, origin="suggestion"), 200)

    assert (made["status"], made["link_type"], made["origin"]) == ("confirmed", "duplicate",
                                                                    "suggestion")  # fmt: skip
    assert made["ticket"]["id"] == str(b) and made["similarity"] >= 0.99
    assert made["decided_by"]["id"] == str(org.agent.user_id)
    again = expect(link(client, org, b, a), 200)  # either direction: the same link
    assert again["id"] == made["id"]
    for this, other in ((a, b), (b, a)):
        (listed,) = links_of(client, org, this)
        assert (listed["id"], listed["ticket"]["id"]) == (made["id"], str(other))
        ((kind, actor, metadata),) = events(urls, org, this)
        assert (kind, actor) == ("ticket_linked", org.agent.user_id)
        assert metadata["other_ticket_id"] == str(other) and metadata["link_id"] == made["id"]
    after = expect(client.get(f"{API}/tickets/{b}", headers=org.admin.headers), 200)
    assert (after["status"], after["version"]) == (before["status"], before["version"])
    item = next(i for i in similar(client, org, a)["items"] if i["ticket"]["id"] == str(b))
    assert item["possible_duplicate"] is False and item["links"][0]["status"] == "confirmed"


async def test_rejecting_hides_the_suggestion_and_unlinking_keeps_the_record(
    client: TestClient, settings: Settings, database: Database, embedder_dir: Path,
    urls: StackUrls,
) -> None:  # fmt: skip
    org = new_org(client, settings, "rej")
    a = ticket(client, org, DOUBLE_CHARGE)
    b = ticket(client, org, DOUBLE_CHARGE)
    await embed(database, embedder_dir, org, a, b)

    rejected = expect(link(client, org, a, b, path="links/reject"), 200)
    assert rejected["status"] == "rejected"
    item = next(i for i in similar(client, org, a)["items"] if i["ticket"]["id"] == str(b))
    assert item["possible_duplicate"] is False and item["links"][0]["status"] == "rejected"
    assert [e[0] for e in events(urls, org, a)] == ["duplicate_suggestion_rejected"]
    assert events(urls, org, b) == []
    assert links_of(client, org, a) == []

    expect(link(client, org, a, b), 200)  # changed mind: confirmed
    unlinked = expect(link(client, org, b, a, path="links/reject"), 200)
    assert unlinked["id"] == rejected["id"] and unlinked["status"] == "rejected"
    assert [e[0] for e in events(urls, org, b)] == ["ticket_linked", "ticket_unlinked"]


def test_link_targets_must_be_another_ticket_of_the_organisation(
    client: TestClient, settings: Settings
) -> None:
    org = new_org(client, settings, "lnkv")
    other_org = new_org(client, settings, "lnkw")
    a = org.ticket_ids[0]
    foreign = other_org.ticket_ids[0]
    for target in (a, foreign, uuid.uuid4()):
        response = link(client, org, a, target)
        assert response.status_code == 422, target
        assert response.json()["errors"][0]["loc"] == ["body", "target_ticket_id"]
    # Another organisation's foreign ticket and a random id get the same message.
    messages = {link(client, org, a, t).json()["errors"][0]["msg"] for t in (foreign, uuid.uuid4())}
    assert len(messages) == 1
    assert link(client, org, uuid.uuid4(), a).status_code == 404
    customer = client.post(f"{API}/tickets/{a}/links", json={"target_ticket_id": str(a)},
                           headers=org.customer.headers)  # fmt: skip
    assert customer.status_code == 403


def test_duplicate_settings_default_change_and_validation(
    client: TestClient, settings: Settings
) -> None:
    org = new_org(client, settings, "dups")
    path, admin = f"{API}/ai-settings", org.admin.headers
    body = expect(client.get(path, headers=admin), 200)
    assert (body["duplicate_suggestions_enabled"], body["duplicate_threshold"]) == (True, 0.95)
    assert set_ai(client, org, duplicate_threshold=0.8)["duplicate_threshold"] == 0.8
    for bad in ({"duplicate_threshold": 0.69}, {"duplicate_threshold": 1.0},
                {"duplicate_suggestions_enabled": None}):  # fmt: skip
        assert client.patch(path, json=bad, headers=admin).status_code == 422, bad


# ------------------------------------------------------------- priority signal (P6-T4)


async def test_priority_counts_other_customers_reporting_the_same_thing_within_a_day(
    client: TestClient, settings: Settings, database: Database, embedder_dir: Path,
    urls: StackUrls,
) -> None:  # fmt: skip
    org = new_org(client, settings, "prio")
    mine = ticket(client, org, DOUBLE_CHARGE)
    again = ticket(client, org, DOUBLE_CHARGE)  # same customer: a repeat contact, not a cluster
    other_customer, theirs = uuid7(), uuid7()
    with as_app(urls, org.id) as conn:
        conn.execute(
            "INSERT INTO customers (id, organization_id, email) VALUES (%s, %s, %s)",
            (other_customer, org.id, f"other-{other_customer.hex[:8]}@example.test"),
        )
        conn.execute(
            "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, "
            "description) VALUES (%s, %s, %s, %s, %s, %s)",
            (theirs, org.id, reference(), other_customer, *DOUBLE_CHARGE),
        )
        model = harness_model_id()
        conn.execute(
            "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
            "category_label, category_confidence, category_top_k, needs_review, "
            "classifier_model_id, latency_ms) VALUES (%s, %s, %s, 'created', 'partial', "
            "'payment_issues', 0.9, '[]'::jsonb, false, %s, 3)",
            (uuid7(), org.id, mine, model),
        )
    path = f"{API}/tickets/{mine}/ai-analysis"
    before = expect(client.get(path, headers=org.agent.headers), 200)["priority"]
    assert "duplicate_cluster" not in {r["code"] for r in before["reasons"]}
    assert any("not embedded" in note for note in before["notes"])

    await embed(database, embedder_dir, org, mine, again, theirs)
    priority = expect(client.get(path, headers=org.agent.headers), 200)["priority"]

    reasons = {r["code"]: (r["points"], r["detail"]) for r in priority["reasons"]}
    assert reasons["duplicate_cluster"] == (5, "1")  # only the other customer's ticket
    assert not any("not embedded" in note for note in priority["notes"])
