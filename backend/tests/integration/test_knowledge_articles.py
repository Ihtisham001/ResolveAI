"""Knowledge base articles (P7-T1): lifecycle, visibility by permission, versions, validation."""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app
from tests.integration.security.world import API, build_org, expect

pytestmark = pytest.mark.integration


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
    return build_org(client, AccessTokenService(settings), "kb")


def create(client: TestClient, org: Any, **body: Any) -> Any:
    payload = {"title": "Refund policy", "body_markdown": "## Refunds\nWithin 30 days.", **body}
    return expect(client.post(f"{API}/kb/articles", json=payload, headers=org.admin.headers), 201)


def change(client: TestClient, org: Any, method: str, path: str, version: int, **json: Any) -> Any:
    return client.request(
        method,
        f"{API}/kb/articles/{path}",
        json=json or None,
        headers={**org.admin.headers, "If-Match": f'"{version}"'},
    )


def test_draft_publish_edit_archive_and_publish_again(
    client: TestClient, org: Any, urls: StackUrls
) -> None:
    draft = create(client, org)
    assert (draft["status"], draft["version"], draft["index_status"]) == ("draft", 1, "not_indexed")
    assert draft["author"]["id"] == str(org.admin.user_id)

    published = expect(change(client, org, "POST", f"{draft['id']}/publish", 1), 200)
    assert (published["status"], published["version"]) == ("published", 2)
    assert published["published_at"] is not None

    edited = expect(
        change(client, org, "PATCH", draft["id"], 2, body_markdown="## Refunds\nWithin 14 days."),
        200,
    )
    assert (edited["status"], edited["version"]) == ("published", 3)  # stays published
    assert change(client, org, "PATCH", draft["id"], 2, title="Old").status_code == 409

    archived = expect(change(client, org, "DELETE", draft["id"], 3), 200)
    assert (archived["status"], archived["archived_at"] is not None) == ("archived", True)
    again = expect(change(client, org, "POST", f"{draft['id']}/publish", 4), 200)
    assert (again["status"], again["archived_at"]) == ("published", None)

    with as_app(urls, org.id) as conn:
        actions = [
            row[0]
            for row in conn.execute(
                "SELECT action FROM audit_logs WHERE entity_id = %s ORDER BY created_at",
                (uuid.UUID(draft["id"]),),
            )
        ]
    assert actions == ["kb.article_published", "kb.article_archived", "kb.article_published"]


def test_agents_read_published_articles_only_and_cannot_change_them(
    client: TestClient, org: Any
) -> None:
    draft = create(client, org, title="Internal draft")
    live = create(client, org, title="Shipping times")
    expect(change(client, org, "POST", f"{live['id']}/publish", 1), 200)
    agent = org.agent.headers

    listed = expect(client.get(f"{API}/kb/articles", headers=agent), 200)
    assert [a["id"] for a in listed["items"]] == [live["id"]]
    assert client.get(f"{API}/kb/articles/{draft['id']}", headers=agent).status_code == 404
    assert client.get(f"{API}/kb/articles/{live['id']}", headers=agent).status_code == 200
    assert client.post(f"{API}/kb/articles", json={"title": "x"}, headers=agent).status_code == 403
    assert client.get(f"{API}/kb/articles", headers=org.customer.headers).status_code == 403

    admin = expect(client.get(f"{API}/kb/articles", headers=org.admin.headers), 200)
    assert {a["id"] for a in admin["items"]} >= {draft["id"], live["id"]}
    drafts = expect(
        client.get(f"{API}/kb/articles", params={"status": "draft"}, headers=org.admin.headers),
        200,
    )
    assert draft["id"] in {a["id"] for a in drafts["items"]}
    assert live["id"] not in {a["id"] for a in drafts["items"]}
    counts = expect(client.get(f"{API}/kb/article-counts", headers=org.admin.headers), 200)
    assert counts["published"] >= 1 and counts["draft"] >= 1


def test_title_search_treats_wildcards_literally(client: TestClient, org: Any) -> None:
    create(client, org, title="100% refund guide")
    create(client, org, title="Delivery guide")
    found = expect(
        client.get(f"{API}/kb/articles", params={"q": "100%"}, headers=org.admin.headers), 200
    )
    assert [a["title"] for a in found["items"]] == ["100% refund guide"]
    anything = expect(
        client.get(f"{API}/kb/articles", params={"q": "%"}, headers=org.admin.headers), 200
    )
    assert [a["title"] for a in anything["items"]] == ["100% refund guide"]


def test_validation(client: TestClient, org: Any) -> None:
    path, admin = f"{API}/kb/articles", org.admin.headers
    too_long = {"title": "a", "body_markdown": "b" * 100_001}
    for bad in ({"title": "   "}, {"title": "x" * 201}, too_long, {"title": "a", "extra": 1}):
        assert client.post(path, json=bad, headers=admin).status_code == 422, bad
    wrong_category = client.post(
        path, json={"title": "a", "category_id": str(uuid.uuid4())}, headers=admin
    )
    assert wrong_category.status_code == 422
    assert wrong_category.json()["errors"][0]["loc"] == ["body", "category_id"]
    empty = create(client, org, body_markdown="  ")
    refused = change(client, org, "POST", f"{empty['id']}/publish", 1)
    assert refused.status_code == 409  # nothing to publish
    assert change(client, org, "PATCH", empty["id"], 1).status_code == 422  # nothing to change
    no_version = client.patch(f"{path}/{empty['id']}", json={"title": "b"}, headers=admin)
    assert no_version.status_code == 428


def test_category_can_be_set_and_cleared(client: TestClient, org: Any) -> None:
    response = client.get(f"{API}/ticket-categories", headers=org.admin.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    first = (body["items"] if isinstance(body, dict) else body)[0]
    article = create(client, org, category_id=first["id"])
    assert article["category"]["id"] == first["id"]
    cleared = expect(change(client, org, "PATCH", article["id"], 1, category_id=None), 200)
    assert cleared["category"] is None
