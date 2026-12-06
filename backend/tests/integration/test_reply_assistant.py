"""Reply suggestions (P7-T4, P7-T5) through the API with the fetched embedder and a fake LLM.

Covers the Phase 7 DoD: abstention, "never sends without approval", the LLM-down fallback and
cross-tenant retrieval, plus the audit row and the agent's decision. Without the released models
the tests skip, unless RESOLVEAI_REQUIRE_MODELS=1.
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
from app.modules.assistant.llm import Ollama
from app.modules.auth.tokens import AccessTokenService
from app.modules.knowledge import indexing
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.similarity.service import EmbedderCache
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
    "## Refund timing\n\nCard refunds appear within 5 to 10 working days after we confirm the "
    "return. PayPal refunds appear within 24 hours.",
)
REFUND_TICKET = ("Where is my refund?", "You received my return last week but my card has "
                 "not been refunded yet. How long does it take?")  # fmt: skip
TYRES = ("Car tyres", "Do you sell winter car tyres for a Volvo estate?")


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
    for org in CREATED_ORGS:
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


class FakeLlm:
    model = "fake-llm"

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    async def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answer


@pytest.fixture
def use_llm(client: TestClient) -> Iterator[Any]:
    state = client.app.state  # type: ignore[attr-defined]
    original = state.llm
    yield lambda fake: setattr(state, "llm", fake)
    state.llm = original


async def kb_org(
    client: TestClient, settings: Settings, database: Database, models: Path, label: str,
    *articles: tuple[str, str],
) -> Any:  # fmt: skip
    org = build_org(client, AccessTokenService(settings), label)
    CREATED_ORGS.append(org.id)
    for title, body in articles:
        draft = expect(client.post(f"{API}/kb/articles",
                                   json={"title": title, "body_markdown": body},
                                   headers=org.admin.headers), 201)  # fmt: skip
        expect(client.post(f"{API}/kb/articles/{draft['id']}/publish",
                           headers={**org.admin.headers, "If-Match": '"1"'}), 200)  # fmt: skip
        await indexing.index_article(
            database.sessionmaker, EmbedderCache(models), org.id, uuid.UUID(draft["id"])
        )
    return org


def ticket(client: TestClient, org: Any, text: tuple[str, str]) -> str:
    body = expect(client.post(f"{API}/portal/tickets",
                              json={"subject": text[0], "description": text[1]},
                              headers=org.customer.headers), 201)  # fmt: skip
    return str(body["id"])


def suggest(client: TestClient, org: Any, ticket_id: str) -> Any:
    return expect(
        client.post(f"{API}/tickets/{ticket_id}/reply-suggestions", headers=org.agent.headers), 201
    )


def messages(urls: StackUrls, org: Any, ticket_id: str) -> int:
    with as_app(urls, org.id) as conn:
        row = conn.execute(
            "SELECT count(*) FROM ticket_messages WHERE ticket_id = %s", (uuid.UUID(ticket_id),)
        ).fetchone()
    assert row is not None
    return int(row[0])


async def test_a_grounded_draft_with_its_sources_is_stored_and_never_sent(
    client: TestClient, settings: Settings, database: Database, models: Path, urls: StackUrls,
    use_llm: Any,
) -> None:  # fmt: skip
    org = await kb_org(client, settings, database, models, "rag", REFUNDS)
    fake = FakeLlm("Card refunds appear within 5 to 10 working days after we confirm it [1].")
    use_llm(fake)
    ticket_id = ticket(client, org, REFUND_TICKET)
    before = messages(urls, org, ticket_id)

    body = suggest(client, org, ticket_id)

    assert (body["outcome"], body["status"], body["model"]) == ("answered", "generated", "fake-llm")
    assert body["draft"] == fake.answer
    assert body["validation"]["ok"] is True and body["validation"]["cited"] == [1]
    assert body["sources"][0]["title"] == "Refund policy"
    assert body["sources"][0]["heading_path"] == "Refund timing"
    assert body["prompt_version"] == "reply-v1"
    assert "[1] Refund policy > Refund timing" in fake.prompts[0]
    assert REFUND_TICKET[0] in fake.prompts[0]
    assert messages(urls, org, ticket_id) == before  # the assistant never sends
    with as_app(urls, org.id) as conn:
        row = conn.execute(
            "SELECT requested_by, outcome, retrieved, llm_model FROM ai_response_suggestions "
            "WHERE id = %s",
            (uuid.UUID(body["id"]),),
        ).fetchone()
    assert row is not None
    assert (row[0], row[1], row[3]) == (org.agent.user_id, "answered", "fake-llm")
    assert row[2][0]["number"] == 1 and "content" not in row[2][0]  # ids and scores, no text
    again = expect(client.get(f"{API}/reply-suggestions/{body['id']}",
                              headers=org.agent.headers), 200)  # fmt: skip
    assert again["draft"] == body["draft"]


async def test_out_of_scope_questions_get_not_enough_information_without_the_llm(
    client: TestClient, settings: Settings, database: Database, models: Path, use_llm: Any
) -> None:
    org = await kb_org(client, settings, database, models, "ragx", REFUNDS)
    fake = FakeLlm("should not be called")
    use_llm(fake)
    body = suggest(client, org, ticket(client, org, TYRES))
    assert (body["outcome"], body["draft"]) == ("insufficient_context", None)
    assert body["message"].startswith("Not enough information in the knowledge base")
    assert fake.prompts == []


async def test_the_models_own_decline_and_flagged_drafts(
    client: TestClient, settings: Settings, database: Database, models: Path, use_llm: Any
) -> None:
    org = await kb_org(client, settings, database, models, "ragd", REFUNDS)
    ticket_id = ticket(client, org, REFUND_TICKET)
    use_llm(FakeLlm("INSUFFICIENT"))
    assert suggest(client, org, ticket_id)["outcome"] == "insufficient_context"

    use_llm(FakeLlm("Refunds take 3 days. See the policy [7]."))
    flagged = suggest(client, org, ticket_id)
    assert flagged["outcome"] == "answered"
    assert flagged["validation"]["uncited_claims"] == ["Refunds take 3 days."]
    assert flagged["validation"]["invalid_citations"] == [7]
    assert flagged["message"].startswith("Check the flagged sentences")


async def test_an_unreachable_llm_falls_back_to_passages(
    client: TestClient, settings: Settings, database: Database, models: Path, use_llm: Any
) -> None:
    org = await kb_org(client, settings, database, models, "ragl", REFUNDS)
    use_llm(Ollama("http://127.0.0.1:9", "qwen2.5:7b", timeout=2))
    body = suggest(client, org, ticket(client, org, REFUND_TICKET))
    assert (body["outcome"], body["draft"]) == ("llm_unavailable", None)
    assert body["sources"] and body["sources"][0]["title"] == "Refund policy"
    assert body["message"].startswith("AI drafting is unavailable")


async def test_retrieval_never_uses_another_organisations_articles(
    client: TestClient, settings: Settings, database: Database, models: Path, use_llm: Any
) -> None:
    await kb_org(client, settings, database, models, "ragown", REFUNDS)  # has the answer
    empty = await kb_org(client, settings, database, models, "ragempty")  # has no articles
    fake = FakeLlm("x")
    use_llm(fake)
    body = suggest(client, empty, ticket(client, empty, REFUND_TICKET))
    assert (body["outcome"], body["sources"]) == ("insufficient_context", [])
    assert fake.prompts == []
    other = build_org(client, AccessTokenService(settings), "ragother")
    assert client.get(f"{API}/reply-suggestions/{body['id']}",
                      headers=other.agent.headers).status_code == 404  # fmt: skip


async def test_the_agent_records_using_or_discarding_a_draft(
    client: TestClient, settings: Settings, database: Database, models: Path, use_llm: Any
) -> None:
    org = await kb_org(client, settings, database, models, "ragu", REFUNDS)
    use_llm(FakeLlm("Card refunds take 5 to 10 working days [1]."))
    ticket_id = ticket(client, org, REFUND_TICKET)
    first, second = suggest(client, org, ticket_id), suggest(client, org, ticket_id)
    decision = f"{API}/reply-suggestions/{first['id']}/decision"
    agent = org.agent.headers

    other_ticket = ticket(client, org, TYRES)
    wrong = client.post(f"{API}/tickets/{other_ticket}/messages",
                        json={"body": "Hi", "visibility": "public"}, headers=agent)  # fmt: skip
    assert wrong.status_code == 201, wrong.text
    refused = client.post(decision, json={"status": "used", "message_id": wrong.json()["id"]},
                          headers=agent)  # fmt: skip
    assert refused.status_code == 422  # a reply on another ticket

    sent = client.post(f"{API}/tickets/{ticket_id}/messages",
                       json={"body": "Card refunds take 5 to 10 working days.",
                             "visibility": "public"}, headers=agent)  # fmt: skip
    assert sent.status_code == 201, sent.text
    used = expect(client.post(decision, json={"status": "used", "message_id": sent.json()["id"]},
                              headers=agent), 200)  # fmt: skip
    assert (used["status"], used["sent_message_id"]) == ("used", sent.json()["id"])
    assert client.post(decision, json={"status": "discarded"}, headers=agent).status_code == 409
    discarded = expect(client.post(f"{API}/reply-suggestions/{second['id']}/decision",
                                   json={"status": "discarded"}, headers=agent), 200)  # fmt: skip
    assert discarded["status"] == "discarded"
    assert client.post(f"{API}/tickets/{ticket_id}/reply-suggestions",
                       headers=org.customer.headers).status_code == 403  # fmt: skip
