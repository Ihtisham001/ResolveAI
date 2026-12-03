"""P3-T4 ticket search, date ranges, sorting and cursors over HTTP against the real database.

Text search (full text with stemming, fuzzy subject, exact reference), the date ranges'
boundaries, every sort in both directions with ties, page walks that return every row exactly
once, and the P3-T3 cursor format of the default order. Isolation (other organisations, other
customers, internal notes) and hostile input are in security/test_ticket_search_access.py.
"""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from app.modules.tickets.search import PRIORITY_RANK
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app
from tests.integration.security.world import API, Org, Principal, build_org, expect

pytestmark = pytest.mark.integration

STAFF_SORTS = ["-created_at", "created_at", "-updated_at", "updated_at", "-priority", "priority"]
CUSTOMER_SORTS = ["-created_at", "created_at", "-updated_at", "updated_at"]
# build_org gives every organisation two tickets: "Payment fails at checkout" / "The card is
# declined although the bank shows no attempt."
TEXTS = {
    "refund": ("Refund not received", "I returned the item two weeks ago and heard nothing."),
    "password": ("Password reset email never arrives", "The link expired before I used it."),
    "export": ("Cannot export invoices", "Clicking the button does nothing at all."),
}


@pytest.fixture(scope="module")
def settings(urls: StackUrls, migrated: None) -> Settings:
    return auth_settings(
        database_url=urls.app_db,
        redis_url=urls.redis,
        auth_rate_limit_per_minute=100_000,
        public_app_url="https://app.test/",
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(settings), base_url="https://testserver", raise_server_exceptions=False
    ) as test:
        yield test


@pytest.fixture(scope="module")
def tokens(settings: Settings) -> AccessTokenService:
    return AccessTokenService(settings)


@pytest.fixture
def org(client: TestClient, tokens: AccessTokenService) -> Org:
    """A fresh organisation with five tickets of its customer (two payment, three from TEXTS)."""
    org = build_org(client, tokens, "ts")
    for subject, description in TEXTS.values():
        org.ticket_ids.append(open_ticket(client, org.customer, subject, description))
    return org


# ------------------------------------------------------------------------------ helpers


def open_ticket(client: TestClient, who: Principal, subject: str, description: str) -> uuid.UUID:
    body = expect(
        client.post(f"{API}/portal/tickets", json={"subject": subject, "description": description},
                    headers=who.headers),
        201,
    )  # fmt: skip
    return uuid.UUID(body["id"])


def staff_list(client: TestClient, org: Org, **params: Any) -> dict[str, Any]:
    return expect(client.get(f"{API}/tickets", params=params, headers=org.agent.headers), 200)


def ids(client: TestClient, org: Org, **params: Any) -> list[uuid.UUID]:
    return [uuid.UUID(item["id"]) for item in staff_list(client, org, **params)["items"]]


def portal_ids(client: TestClient, who: Principal, **params: Any) -> list[uuid.UUID]:
    body = expect(client.get(f"{API}/portal/tickets", params=params, headers=who.headers), 200)
    return [uuid.UUID(item["id"]) for item in body["items"]]


def walk(
    client: TestClient, path: str, who: Principal, *, limit: int, **params: Any
) -> list[uuid.UUID]:
    """Every page of a list, following next_cursor; fails on a page that is too long."""
    seen: list[uuid.UUID] = []
    cursor: str | None = None
    for _ in range(50):
        query = {**params, "limit": limit} | ({"cursor": cursor} if cursor else {})
        page = expect(client.get(f"{API}{path}", params=query, headers=who.headers), 200)
        assert len(page["items"]) <= limit
        seen += [uuid.UUID(item["id"]) for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            return seen
    raise AssertionError("the page walk did not end")


def details(client: TestClient, org: Org) -> dict[uuid.UUID, dict[str, Any]]:
    return {
        ticket_id: expect(client.get(f"{API}/tickets/{ticket_id}", headers=org.admin.headers), 200)
        for ticket_id in org.ticket_ids
    }


def expected_order(rows: dict[uuid.UUID, dict[str, Any]], sort: str) -> list[uuid.UUID]:
    """The order a sort must give, computed here from the tickets' own fields."""
    field = sort.removeprefix("-")

    def key(ticket_id: uuid.UUID) -> tuple[Any, ...]:
        row = rows[ticket_id]
        if field == "updated_at":
            return (datetime.fromisoformat(row["updated_at"]), ticket_id)
        if field == "priority":
            return (PRIORITY_RANK[row["priority"]], ticket_id)
        return (ticket_id,)  # created_at: UUIDv7 ids are in creation order

    return sorted(rows, key=key, reverse=sort.startswith("-"))


def set_with_ties(urls: StackUrls, org: Org, priorities: dict[uuid.UUID, str]) -> None:
    """Change priorities in one transaction, so the changed tickets share one updated_at."""
    with as_app(urls, org.id) as conn:
        for ticket_id, priority in priorities.items():
            conn.execute("UPDATE tickets SET priority = %s WHERE id = %s", (priority, ticket_id))


# ------------------------------------------------------------------------------- search


def test_full_text_search_stems_and_covers_subject_and_description(
    client: TestClient, org: Org
) -> None:
    payment = org.ticket_ids[:2]
    refund, password, export = org.ticket_ids[2:]
    assert ids(client, org, q="refunds") == [refund]  # stemmed subject word
    assert ids(client, org, q="returned item") == [refund]  # description only
    assert set(ids(client, org, q="declined")) == set(payment)  # description only
    assert ids(client, org, q="password expired") == [password]  # subject AND description
    assert ids(client, org, q='"export invoices"') == [export]  # phrase
    assert ids(client, org, q="nothing -button") == [refund]  # exclusion
    assert ids(client, org, q="checkout or invoices") == [export, *reversed(payment)]
    assert ids(client, org, q="xylophone") == []
    # Stop words alone make an empty query: no match rather than an error.
    assert ids(client, org, q="the and") == []


def test_fuzzy_search_tolerates_small_subject_typos(client: TestClient, org: Org) -> None:
    payment = org.ticket_ids[:2]
    refund, password, export = org.ticket_ids[2:]
    # Word similarity (pg_trgm) of at least 0.6 with a subject word.
    assert set(ids(client, org, q="paymet")) == set(payment)  # 0.71
    assert ids(client, org, q="passwrd") == [password]  # 0.63
    assert ids(client, org, q="refunf") == [refund]  # 0.71
    assert ids(client, org, q="invoic") == [export]  # a word's beginning, 0.86
    # Below the threshold, and not a lexeme either: no match (documented limits).
    assert ids(client, org, q="refnd") == []  # 0.5
    assert ids(client, org, q="exprot") == []  # 0.57
    # Fuzzy matching is on the subject only: a description typo finds nothing.
    assert ids(client, org, q="declnied") == []
    # Two characters are too short for fuzzy matching (full text only).
    assert ids(client, org, q="pa") == []


def test_a_reference_finds_its_ticket_in_any_case(client: TestClient, org: Org) -> None:
    rows = details(client, org)
    target = org.ticket_ids[3]
    reference = rows[target]["reference"]
    assert ids(client, org, q=reference) == [target]
    assert ids(client, org, q=reference.lower()) == [target]
    assert portal_ids(client, org.customer, q=reference.lower()) == [target]
    prefix, number = reference.split("-")
    assert ids(client, org, q=f"{prefix}-{int(number) + 100:06d}") == []


def test_search_combines_with_filters_and_sorts(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    first, second = org.ticket_ids[:2]
    set_with_ties(urls, org, {first: "critical"})
    assert ids(client, org, q="declined", sort="-priority") == [first, second]
    assert ids(client, org, q="declined", sort="priority") == [second, first]
    assert ids(client, org, q="declined", priority="critical") == [first]
    assert ids(client, org, q="declined", status="closed") == []
    assert portal_ids(client, org.customer, q="declined", sort="created_at") == [first, second]


# -------------------------------------------------------------------------- date ranges


def test_created_ranges_include_from_and_exclude_to(client: TestClient, org: Org) -> None:
    rows = details(client, org)
    created = {ticket_id: datetime.fromisoformat(row["created_at"]) for ticket_id, row in
               rows.items()}  # fmt: skip
    middle = sorted(created.values())[2]
    # The same instant in another timezone selects the same rows.
    for moment in (middle, middle.astimezone(timezone(timedelta(hours=5, minutes=30)))):
        stamp = moment.isoformat()
        on_or_after = {t for t, at in created.items() if at >= middle}
        before = {t for t, at in created.items() if at < middle}
        assert set(ids(client, org, created_from=stamp)) == on_or_after
        assert set(ids(client, org, created_to=stamp)) == before
        assert set(portal_ids(client, org.customer, created_from=stamp)) == on_or_after
    assert len(on_or_after) == 3 and len(before) == 2
    later = (middle + timedelta(microseconds=1)).isoformat()
    exactly = [t for t, at in created.items() if at == middle]
    assert ids(client, org, created_from=middle.isoformat(), created_to=later) == exactly


def test_updated_ranges(client: TestClient, urls: StackUrls, org: Org) -> None:
    changed = set(org.ticket_ids[1:3])
    set_with_ties(urls, org, dict.fromkeys(changed, "high"))
    rows = details(client, org)
    stamps = {datetime.fromisoformat(rows[t]["updated_at"]) for t in changed}
    assert len(stamps) == 1  # one transaction, one now()
    stamp = stamps.pop().isoformat()
    assert set(ids(client, org, updated_from=stamp)) == changed
    assert set(ids(client, org, updated_to=stamp)) == set(org.ticket_ids) - changed
    assert set(portal_ids(client, org.customer, updated_from=stamp)) == changed


@pytest.mark.parametrize(
    "params",
    [
        {"created_from": "2026-12-03T10:00:00"},  # no timezone
        {"updated_to": "2026-12-03"},  # a date is not an instant
        {"created_from": "yesterday"},
        {"created_from": "2026-12-03T10:00:00Z", "created_to": "2026-12-03T10:00:00Z"},
        {"updated_from": "2026-12-03T10:00:00Z", "updated_to": "2026-12-03T09:00:00Z"},
    ],
)
def test_bad_ranges_are_422(client: TestClient, org: Org, params: dict[str, str]) -> None:
    for path, who in (("/tickets", org.agent), ("/portal/tickets", org.customer)):
        response = client.get(f"{API}{path}", params=params, headers=who.headers)
        assert response.status_code == 422, (path, params, response.text)
        assert response.headers["content-type"].startswith("application/problem+json")
        assert params[response.json()["errors"][0]["loc"][1]] is not None


# ------------------------------------------------------------------------------ sorting


def test_every_staff_sort_pages_through_every_ticket_once_despite_ties(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    t = org.ticket_ids
    # Ties on priority (critical x2, low x2) and on updated_at (four tickets in one transaction).
    set_with_ties(urls, org, {t[0]: "critical", t[1]: "low", t[3]: "critical", t[4]: "low"})
    rows = details(client, org)
    assert len({rows[i]["updated_at"] for i in t}) == 2
    for sort in STAFF_SORTS:
        expected = expected_order(rows, sort)
        assert ids(client, org, sort=sort) == expected, sort
        for limit in (1, 2, 3):
            assert walk(client, "/tickets", org.agent, limit=limit, sort=sort) == expected, (
                sort, limit,
            )  # fmt: skip


def test_every_customer_sort_pages_through_every_ticket_once(
    client: TestClient, urls: StackUrls, org: Org
) -> None:
    t = org.ticket_ids
    set_with_ties(urls, org, {t[0]: "high", t[2]: "high", t[4]: "high"})
    rows = details(client, org)
    for sort in CUSTOMER_SORTS:
        expected = expected_order(rows, sort)
        assert portal_ids(client, org.customer, sort=sort) == expected, sort
        for limit in (1, 2):
            assert walk(client, "/portal/tickets", org.customer, limit=limit, sort=sort) == (
                expected
            ), (sort, limit)


def test_customers_cannot_sort_by_priority(client: TestClient, org: Org) -> None:
    for sort in ("priority", "-priority"):
        response = client.get(f"{API}/portal/tickets", params={"sort": sort},
                              headers=org.customer.headers)  # fmt: skip
        assert response.status_code == 422, response.text
    for sort in ("subject", "-id", "created_at,priority", "+created_at", ""):
        response = client.get(f"{API}/tickets", params={"sort": sort}, headers=org.agent.headers)
        assert response.status_code == 422, (sort, response.text)


# ------------------------------------------------------------------------------ cursors


def test_the_default_order_keeps_the_p3_t3_cursor(client: TestClient, org: Org) -> None:
    """Backward compatibility: newest first, and the cursor is the last ticket's id."""
    newest_first = list(reversed(org.ticket_ids))
    implicit = staff_list(client, org, limit=2)
    explicit = staff_list(client, org, limit=2, sort="-created_at")
    assert implicit == explicit
    assert implicit["next_cursor"] == str(newest_first[1])
    # A cursor made by P3-T3 (any ticket id) still continues after that ticket.
    assert ids(client, org, cursor=str(newest_first[2])) == newest_first[3:]
    assert portal_ids(client, org.customer, cursor=str(newest_first[0])) == newest_first[1:]


def test_cursors_belong_to_their_sort(client: TestClient, org: Org) -> None:
    cursors = {
        sort: staff_list(client, org, limit=1, sort=sort)["next_cursor"] for sort in STAFF_SORTS
    }
    assert all(cursors.values())
    assert cursors["-created_at"] == str(max(org.ticket_ids))
    assert len(set(cursors.values())) == len(STAFF_SORTS)
    for made_for, cursor in cursors.items():
        for used_with in STAFF_SORTS:
            response = client.get(f"{API}/tickets", params={"sort": used_with, "cursor": cursor},
                                  headers=org.agent.headers)  # fmt: skip
            expected = 200 if used_with == made_for else 400
            assert response.status_code == expected, (made_for, used_with, response.text)
            if expected == 400:
                assert response.json()["type"].endswith("#bad-request")


def test_tampered_cursors_are_400(client: TestClient, org: Org) -> None:
    cursor = staff_list(client, org, limit=1, sort="-updated_at")["next_cursor"]
    for bad in (cursor[:-2], cursor + "x", cursor[::-1], "x" * 256, "%00", cursor.upper()):
        response = client.get(f"{API}/tickets", params={"sort": "-updated_at", "cursor": bad},
                              headers=org.agent.headers)  # fmt: skip
        assert response.status_code == 400, (bad, response.text)
    too_long = client.get(f"{API}/tickets", params={"sort": "-updated_at", "cursor": "x" * 257},
                          headers=org.agent.headers)  # fmt: skip
    assert too_long.status_code == 422
