"""P3-T3 unit tests: the status transition table (every cell), who may take which edge, the
reopen window setting, If-Match parsing and request validation."""

import itertools
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.errors import AppError
from app.modules.tickets import state_machine as sm
from app.modules.tickets.errors import InvalidIfMatchError, PreconditionRequiredError
from app.modules.tickets.models import TICKET_STATUSES, Ticket
from app.modules.tickets.router import expected_version
from app.modules.tickets.schemas import (
    Assignment,
    CategoryCreate,
    CategoryUpdate,
    StaffMessageCreate,
    StatusChange,
    TicketCreate,
    TicketUpdate,
)
from app.modules.tickets.service import (
    DEFAULT_REOPEN_WINDOW_DAYS,
    reopen_deadline,
    reopen_window_days,
)

# PRODUCT_REQUIREMENTS.md §4.1, written out independently of state_machine.TRANSITIONS.
ALLOWED = {
    ("open", "in_progress"),
    ("open", "escalated"),
    ("in_progress", "pending"),
    ("in_progress", "resolved"),
    ("in_progress", "escalated"),
    ("pending", "in_progress"),
    ("pending", "resolved"),
    ("pending", "escalated"),
    ("resolved", "closed"),
    ("resolved", "open"),
    ("escalated", "in_progress"),
    ("escalated", "resolved"),
}
CELLS = list(itertools.product(TICKET_STATUSES, TICKET_STATUSES))


def test_the_table_covers_exactly_the_database_statuses() -> None:
    assert set(sm.TRANSITIONS) == set(TICKET_STATUSES)
    for targets in sm.TRANSITIONS.values():
        assert targets <= set(TICKET_STATUSES)


@pytest.mark.parametrize(("current", "target"), CELLS, ids=[f"{c}->{t}" for c, t in CELLS])
def test_every_transition_matches_the_requirements(current: str, target: str) -> None:
    assert sm.can_transition(current, target) is ((current, target) in ALLOWED)


@pytest.mark.parametrize(("current", "target"), CELLS, ids=[f"{c}->{t}" for c, t in CELLS])
def test_staff_status_route_takes_every_edge_but_escalation_and_reopen(
    current: str, target: str
) -> None:
    expected = (
        (current, target) in ALLOWED
        and target != "escalated"
        and ((current, target) != ("resolved", "open"))
    )
    assert sm.staff_may_set(current, target) is expected


@pytest.mark.parametrize("status", TICKET_STATUSES)
def test_who_may_do_what_per_status(status: str) -> None:
    assert sm.can_escalate(status) is (status in {"open", "in_progress", "pending"})
    assert sm.customer_may_reopen(status) is (status == "resolved")
    assert sm.customer_may_close(status) is (status == "resolved")
    assert sm.customer_may_reply(status) is (
        status in {"open", "in_progress", "pending", "escalated"}
    )
    assert sm.staff_may_reply_publicly(status) is (status != "closed")


# What the workspace offers per status (P4-T2): every staff-route edge, nothing else.
NEXT_STATUSES = {
    "open": ["in_progress"],
    "in_progress": ["pending", "resolved"],
    "pending": ["in_progress", "resolved"],
    "escalated": ["in_progress", "resolved"],
    "resolved": ["closed"],
    "closed": [],
}


@pytest.mark.parametrize("status", TICKET_STATUSES)
def test_next_statuses_are_exactly_the_staff_status_routes_edges(status: str) -> None:
    assert sm.staff_next_statuses(status) == NEXT_STATUSES[status]
    assert set(sm.staff_next_statuses(status)) == {
        target for target in TICKET_STATUSES if sm.staff_may_set(status, target)
    }


ESCALATABLE = {"open", "in_progress", "pending"}


@pytest.mark.parametrize("status", TICKET_STATUSES)
def test_escalation_is_offered_from_open_in_progress_and_pending_only(status: str) -> None:
    assert sm.can_escalate(status) is (status in ESCALATABLE)


def test_closed_is_final_and_unknown_statuses_go_nowhere() -> None:
    assert not any(sm.can_transition("closed", target) for target in TICKET_STATUSES)
    assert not sm.can_transition("bogus", "open")
    assert not sm.staff_may_set("open", "bogus")


@pytest.mark.parametrize("status", TICKET_STATUSES)
def test_customers_never_see_escalation(status: str) -> None:
    visible = sm.customer_visible_status(status)
    assert visible != "escalated"
    assert visible == ("in_progress" if status == "escalated" else status)


@pytest.mark.parametrize(
    ("settings", "days"),
    [
        ({}, DEFAULT_REOPEN_WINDOW_DAYS),
        ({"reopen_window_days": 14}, 14),
        ({"reopen_window_days": 0}, 0),
        ({"reopen_window_days": 365}, 365),
        ({"reopen_window_days": 366}, DEFAULT_REOPEN_WINDOW_DAYS),
        ({"reopen_window_days": -1}, DEFAULT_REOPEN_WINDOW_DAYS),
        ({"reopen_window_days": "14"}, DEFAULT_REOPEN_WINDOW_DAYS),
        ({"reopen_window_days": 7.5}, DEFAULT_REOPEN_WINDOW_DAYS),
        ({"reopen_window_days": True}, DEFAULT_REOPEN_WINDOW_DAYS),
        ({"reopen_window_days": None}, DEFAULT_REOPEN_WINDOW_DAYS),
    ],
)
def test_reopen_window_setting(settings: dict[str, Any], days: int) -> None:
    assert reopen_window_days(settings) == days


def test_reopen_deadline_only_for_resolved_tickets() -> None:
    resolved_at = datetime(2026, 12, 1, tzinfo=UTC)
    ticket = Ticket(status="resolved", resolved_at=resolved_at)
    assert reopen_deadline(ticket, 7) == resolved_at + timedelta(days=7)
    for status in ("open", "closed", "in_progress"):
        assert reopen_deadline(Ticket(status=status, resolved_at=resolved_at), 7) is None
    assert reopen_deadline(Ticket(status="resolved", resolved_at=None), 7) is None


@pytest.mark.parametrize(
    ("header", "version"),
    [('"3"', 3), ("3", 3), ('W/"12"', 12), (' "7" ', 7), ('"999999999"', 999_999_999)],
)
def test_if_match_versions(header: str, version: int) -> None:
    assert expected_version(header) == version


@pytest.mark.parametrize(
    "header", ['"abc"', '"-1"', '"1.0"', '"1", "2"', "*", '""', '"1234567890"', '"٣"']
)
def test_malformed_if_match_is_a_bad_request(header: str) -> None:
    with pytest.raises(InvalidIfMatchError) as caught:
        expected_version(header)
    assert caught.value.status_code == 400


def test_missing_if_match_is_precondition_required() -> None:
    with pytest.raises(PreconditionRequiredError) as caught:
        expected_version(None)
    assert isinstance(caught.value, AppError)
    assert caught.value.status_code == 428


# ----------------------------------------------------------------------------- schemas

GOOD = {"subject": "Card declined", "description": "My card is declined at every checkout."}


def test_ticket_create_accepts_the_portal_minimums_and_trims() -> None:
    body = TicketCreate.model_validate(
        {"subject": "  Hello  ", "description": "  " + "x" * 20 + "  "}
    )
    assert body.subject == "Hello"
    assert body.description == "x" * 20
    assert body.category_id is None


@pytest.mark.parametrize(
    "changes",
    [
        {"subject": "Hey"},  # 4 characters
        {"subject": "   Hey      "},  # only 3 after trimming
        {"subject": "x" * 201},
        {"description": "x" * 19},
        {"description": " " * 30},
        {"description": "x" * 10_001},
        {"category_id": "not-a-uuid"},
        {"organization_id": str(uuid.uuid4())},  # tenant comes from the token only
        {"source": "import"},  # the server decides the source
        {"status": "closed"},
    ],
)
def test_ticket_create_rejects_invalid_input(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TicketCreate.model_validate({**GOOD, **changes})


def test_ticket_update_needs_a_change_and_never_a_null_priority() -> None:
    with pytest.raises(ValidationError):
        TicketUpdate.model_validate({})
    with pytest.raises(ValidationError):
        TicketUpdate.model_validate({"priority": None})
    with pytest.raises(ValidationError):
        TicketUpdate.model_validate({"priority": "urgent"})
    cleared = TicketUpdate.model_validate({"category_id": None})
    assert cleared.model_fields_set == {"category_id"}


@pytest.mark.parametrize("target", ["escalated", "open", "bogus"])
def test_staff_status_route_cannot_target_escalated_or_open(target: str) -> None:
    with pytest.raises(ValidationError):
        StatusChange.model_validate({"status": target})


def test_assignment_accepts_an_id_me_or_null_and_nothing_else() -> None:
    user = uuid.uuid4()
    assert Assignment.model_validate({"assignee_id": str(user)}).assignee_id == user
    assert Assignment.model_validate({"assignee_id": "me"}).assignee_id == "me"
    assert Assignment.model_validate({"assignee_id": None}).assignee_id is None
    for bad in ({}, {"assignee_id": "you"}, {"assignee_id": 5}):
        with pytest.raises(ValidationError):
            Assignment.model_validate(bad)


def test_messages_and_categories_validate() -> None:
    assert StaffMessageCreate.model_validate({"body": " hi "}).visibility == "public"
    for bad in ({"body": "   "}, {"body": "x", "visibility": "secret"}):
        with pytest.raises(ValidationError):
            StaffMessageCreate.model_validate(bad)
    assert CategoryCreate.model_validate({"key": "returns", "name": "Returns"}).key == "returns"
    for bad in ({"key": "Returns", "name": "R"}, {"key": "r", "name": "R"}, {"key": "ok_key"}):
        with pytest.raises(ValidationError):
            CategoryCreate.model_validate(bad)
    with pytest.raises(ValidationError):
        CategoryUpdate.model_validate({})
    with pytest.raises(ValidationError):
        CategoryUpdate.model_validate({"key": "renamed"})  # keys never change
