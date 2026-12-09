"""Auto-assignment choice (P9-T3, D-P9T3-1): eligibility, capacity, skill, load, fairness."""

import uuid
from datetime import UTC, datetime, timedelta

from app.modules.assignment.rules import Candidate, choose, default_available

T0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
BILLING, SHIPPING = uuid.UUID(int=101), uuid.UUID(int=102)


def agent(
    n: int,
    *,
    open_tickets: int = 0,
    capacity: int = 10,
    available: bool = True,
    skills: frozenset[uuid.UUID] = frozenset(),
    last: datetime | None = None,
) -> Candidate:
    return Candidate(uuid.UUID(int=n), available, capacity, open_tickets, skills, last)


def test_least_loaded_wins() -> None:
    assert choose([agent(1, open_tickets=3), agent(2, open_tickets=1)], None) == agent(
        2, open_tickets=1
    )


def test_unavailable_and_full_agents_are_skipped_and_nobody_left_means_unassigned() -> None:
    away, full = agent(1, available=False), agent(2, open_tickets=5, capacity=5)
    assert choose([away, full, agent(3, open_tickets=4)], None) == agent(3, open_tickets=4)
    assert choose([away, full], None) is None
    assert choose([], BILLING) is None


def test_a_skilled_agent_is_preferred_even_if_busier() -> None:
    skilled = agent(1, open_tickets=4, skills=frozenset({BILLING}))
    assert choose([skilled, agent(2)], BILLING) == skilled
    # Without a category, or for a category nobody available covers, skills do not matter.
    assert choose([skilled, agent(2)], None) == agent(2)
    assert choose([skilled, agent(2)], SHIPPING) == agent(2)


def test_a_full_skilled_agent_falls_back_to_anyone_with_room() -> None:
    skilled_full = agent(1, open_tickets=2, capacity=2, skills=frozenset({BILLING}))
    assert choose([skilled_full, agent(2, open_tickets=7)], BILLING) == agent(2, open_tickets=7)


def test_ties_go_to_whoever_waited_longest_then_never_assigned_first() -> None:
    recent = agent(1, last=T0)
    earlier = agent(2, last=T0 - timedelta(hours=1))
    never = agent(3)
    assert choose([recent, earlier], None) == earlier
    assert choose([recent, earlier, never], None) == never


def test_round_robin_over_a_stream_of_tickets_is_even() -> None:
    """Fairness: 30 tickets over three equal agents give each exactly ten."""
    team = {n: agent(n) for n in (1, 2, 3)}
    counts = dict.fromkeys(team, 0)
    for minute in range(30):
        chosen = choose(team.values(), None)
        assert chosen is not None
        n = chosen.user_id.int
        counts[n] += 1
        team[n] = agent(
            n, open_tickets=team[n].open_tickets + 1, last=T0 + timedelta(minutes=minute)
        )
    assert counts == {1: 10, 2: 10, 3: 10}


def test_defaults_make_agents_available_and_admins_opt_in() -> None:
    assert default_available("agent") is True
    assert default_available("admin") is False
