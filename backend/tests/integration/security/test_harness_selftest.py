"""The harness's own helpers detect what they claim to detect (positive and negative cases)."""

import uuid

import httpx2 as httpx
import pytest

from tests.integration.security.assertions import (
    assert_forbidden,
    assert_hidden_like_missing,
    assert_no_foreign_ids,
    assert_unauthenticated,
    foreign_ids_in,
)
from tests.integration.security.world import World


def response(status: int, body: object, **headers: str) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers)


def test_foreign_id_detection_finds_ids_at_any_depth_and_case() -> None:
    hidden = uuid.uuid4()
    payload = {"items": [{"nested": {"ref": str(hidden).upper()}}], "other": [1, 2]}
    assert foreign_ids_in(payload, [hidden, uuid.uuid4()]) == {hidden}
    with pytest.raises(AssertionError, match="leaked"):
        assert_no_foreign_ids(payload, [hidden])
    assert_no_foreign_ids(payload, [uuid.uuid4()])


def test_hidden_like_missing_rejects_any_difference() -> None:
    missing = response(404, {"type": "not-found", "title": "Resource not found", "request_id": 1})
    same = response(404, {"type": "not-found", "title": "Resource not found", "request_id": 2})
    assert_hidden_like_missing(same, missing)  # request ids may differ
    for leak in (
        response(403, {"type": "forbidden"}),
        response(200, {"id": "x"}),
        response(404, {"type": "not-found", "title": "Gone from another organisation"}),
    ):
        with pytest.raises(AssertionError):
            assert_hidden_like_missing(leak, missing)


def test_status_assertions_reject_the_wrong_status() -> None:
    with pytest.raises(AssertionError):
        assert_unauthenticated(response(403, {}))
    with pytest.raises(AssertionError):
        assert_unauthenticated(response(401, {}))  # no WWW-Authenticate challenge
    assert_unauthenticated(response(401, {}, **{"WWW-Authenticate": "Bearer"}))
    with pytest.raises(AssertionError):
        assert_forbidden(response(200, {}))


def test_world_gives_each_organisation_distinct_principals(world: World) -> None:
    for org in (world.a, world.b):
        assert {p.organization_id for p in org.principals.values()} == {org.id}
        assert {p.role for p in org.principals.values()} == {"admin", "agent", "customer"}
    assert not world.a.known_ids & world.b.known_ids
