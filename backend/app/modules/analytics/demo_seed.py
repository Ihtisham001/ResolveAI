"""Demo support history for analytics (P8-T0).

    python -m app.modules.analytics.demo_seed [--tickets 400] [--days 120] [--seed 7]
                                              [--slug northwind-demo] [--end 2026-12-01T00:00Z]

Creates one **demo organisation** and replays a realistic support history through the real
``TicketService`` (creation, assignment, status changes, replies, escalations, reopenings, ratings)
with a simulated clock, so every row, event and denormalised time is written exactly as the app
writes it. Needs ``RESOLVEAI_DATABASE_URL`` (the app role: RLS and grants apply).

Demo data is marked three ways (D-P8T0-1): the organisation's ``settings.demo_data`` is true and
its name ends in "(demo)", every e-mail address is under ``demo.resolveai.invalid`` (a reserved,
undeliverable domain), and nothing is written to any other organisation. Re-running with an
existing slug changes nothing (the app role cannot delete); use another ``--slug`` or a fresh
database to reseed. The whole seed is one transaction: a run that fails part-way writes nothing,
so the same slug can simply be seeded again.

Deterministic (D-P8T0-2): the same ``--seed``, ``--tickets``, ``--days`` and ``--end`` give the same
tickets, texts, times, statuses and ratings (ids are random UUIDv7s; references are sequential).
Staff passwords: ``RESOLVEAI_DEMO_PASSWORD``, or a random one printed once. Customers get the same
password hash. The worker's sweepers classify and embed the tickets afterwards when it runs.

SLA (P9-T1): the organisation gets ``DEMO_SLA_POLICIES`` (one per priority) before the replay, so
every ticket has due times and the dashboard shows compliance. When the worker runs, its SLA sweep
then alerts on the demo tickets still open past their due times, as it would for real ones.
"""

import argparse
import asyncio
import os
import random
import secrets
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (registers every model: run as a script, nothing else would)
from app.core.config import Settings, get_settings
from app.core.database import Database
from app.core.ids import uuid7
from app.core.tenancy import TenantContext, bind_tenant
from app.modules.auth.passwords import PasswordHasher
from app.modules.customers.models import Customer
from app.modules.notifications.repository import NotificationRepository
from app.modules.organizations.models import Organization
from app.modules.sla.models import SlaPolicy
from app.modules.tickets import state_machine as sm
from app.modules.tickets.defaults import seed_ticket_defaults
from app.modules.tickets.models import Ticket, TicketCategory
from app.modules.tickets.service import TicketService
from app.modules.users.models import Permission, Role, User, role_permissions

DEMO_DOMAIN = "demo.resolveai.invalid"
DEFAULT_SLUG = "northwind-demo"
DEMO_NAME = "Northwind Goods (demo)"
REOPEN_WINDOW = timedelta(days=7)  # the default FR-2.10 window

# (name, e-mail local part, role, speed: multiplies response and resolution times)
STAFF: tuple[tuple[str, str, str, float], ...] = (
    ("Avery Admin", "admin", "admin", 1.3),
    ("Priya Nair", "priya", "agent", 0.7),
    ("Tom Becker", "tom", "agent", 1.0),
    ("Lena Okafor", "lena", "agent", 1.1),
    ("Marco Rossi", "marco", "agent", 1.6),
)
FIRST_NAMES = (
    "Aisha", "Ben", "Chloe", "Dev", "Elena", "Farid", "Grace", "Hiro", "Isla", "Jonah",
    "Kavya", "Liam", "Maya", "Noah", "Olu", "Pia", "Quinn", "Rosa", "Sami", "Tara",
)  # fmt: skip
LAST_NAMES = ("Ahmed", "Brown", "Costa", "Dubois", "Evans", "Fischer", "Gupta", "Hughes")

# Per category: (weight, mean resolution hours, [(subject, description)]); {o} is an order number.
CATALOGUE: dict[str, tuple[float, float, tuple[tuple[str, str], ...]]] = {
    "delivery_issues": (
        0.24,
        30,
        (
            (
                "Order {o} has not arrived",
                "My order {o} was due three days ago and the tracking "
                "page has not changed since it left the warehouse. Can you check where it is?",
            ),
            (
                "Parcel marked delivered but not received",
                "Tracking for {o} says delivered "
                "yesterday, but nothing came to my door and the neighbours have not seen it.",
            ),
            (
                "Wrong item in order {o}",
                "I ordered the oak bookshelf but the box from order {o} "
                "contains a desk lamp. Please send the right item.",
            ),
        ),
    ),
    "refund_requests": (
        0.16,
        40,
        (
            (
                "Refund for returned order {o}",
                "I returned order {o} two weeks ago and the courier "
                "confirmed delivery, but I have not received my refund yet.",
            ),
            (
                "Cancel order {o} and refund",
                "I placed order {o} by mistake this morning. Please "
                "cancel it and refund the payment.",
            ),
        ),
    ),
    "payment_issues": (
        0.14,
        18,
        (
            (
                "Charged twice for order {o}",
                "My card statement shows two payments for order {o}. "
                "Only one order was placed. Please refund the duplicate charge.",
            ),
            (
                "Payment declined at checkout",
                "Checkout keeps saying my card was declined, but my "
                "bank says there is no problem. I am trying to pay for a basket of four items.",
            ),
        ),
    ),
    "account_access": (
        0.12,
        6,
        (
            (
                "Cannot log in to my account",
                "The password reset e-mail never arrives, so I cannot "
                "get into my account to see my orders.",
            ),
            (
                "Account locked after password attempts",
                "My account says it is locked. I need to check the delivery address on order {o}.",
            ),
        ),
    ),
    "product_complaints": (
        0.12,
        36,
        (
            (
                "Chair from order {o} arrived damaged",
                "One leg of the dining chair in order {o} is "
                "cracked. I have photos of the box and the chair.",
            ),
            (
                "Lamp stopped working after a week",
                "The table lamp from order {o} flickers and then "
                "turns off. I have tried two different bulbs.",
            ),
        ),
    ),
    "subscription_issues": (
        0.08,
        20,
        (
            (
                "Cancel my Plus membership",
                "Please cancel my Northwind Plus membership before the "
                "next renewal. I could not find the option in my account.",
            ),
            (
                "Plus free delivery not applied",
                "I am a Plus member but order {o} still charged "
                "delivery. Can you refund the delivery fee?",
            ),
        ),
    ),
    "technical_problems": (
        0.07,
        26,
        (
            (
                "Website checkout page keeps loading",
                "When I press Pay, the page spins forever and "
                "the order never completes. This happens on my phone and my laptop.",
            ),
            (
                "App crashes when opening my orders",
                "The app closes every time I open the Orders tab, so I cannot track order {o}.",
            ),
        ),
    ),
    "general_enquiries": (
        0.07,
        10,
        (
            (
                "Do you deliver to the Channel Islands?",
                "I would like to order a sofa. Do you "
                "deliver to Jersey, and how much would it cost?",
            ),
            (
                "Gift wrapping for order {o}",
                "Can you add gift wrapping to order {o}? It has not shipped yet.",
            ),
        ),
    ),
}
PRIORITY_WEIGHTS = {"low": 0.2, "medium": 0.5, "high": 0.22, "critical": 0.08}
FIRST_RESPONSE_HOURS = {"critical": 0.6, "high": 2.0, "medium": 5.0, "low": 9.0}
AGENT_REPLIES = (
    "Thanks for getting in touch. I am looking into this now and will update you shortly.",
    "Sorry about this. I have checked your account and I am sorting it out for you.",
    "Thank you for the details. I have passed this to the right team and will follow up.",
)
RESOLUTION_REPLIES = (
    "This is now sorted. Please let us know if anything else comes up.",
    "I have completed this for you. You will see the change within a few days.",
)
CUSTOMER_FOLLOW_UPS = (
    "Thanks, here are the details you asked for.",
    "I have attached the information. Please let me know what happens next.",
)
REOPEN_MESSAGES = ("This has happened again, can you take another look?",)
ESCALATION_REASONS = ("Needs a manager's approval for the refund.", "Repeated failure, needs "
                      "the warehouse team.")  # fmt: skip


class SimClock:
    """The simulated "now" the services read."""

    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Actor:
    user_id: uuid.UUID
    context: TenantContext
    speed: float = 1.0


@dataclass
class World:
    org_id: uuid.UUID
    categories: dict[str, uuid.UUID]
    staff: list[Actor]
    customers: list[Actor]
    counts: dict[str, int] = field(default_factory=dict)


# priority -> (first response, resolution) in minutes.
DEMO_SLA_POLICIES: dict[str, tuple[int, int]] = {
    "critical": (30, 8 * 60),
    "high": (60, 24 * 60),
    "medium": (4 * 60, 48 * 60),
    "low": (8 * 60, 96 * 60),
}


def _lognormal(rng: random.Random, mean_hours: float, sigma: float = 0.8) -> timedelta:
    """A skewed duration whose mean is about ``mean_hours`` (support times are skewed)."""
    hours = rng.lognormvariate(0, sigma) * mean_hours / (2.718281828 ** (sigma * sigma / 2))
    return timedelta(hours=max(hours, 0.05))


def _weighted[T](rng: random.Random, weights: dict[T, float]) -> T:
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def creation_times(rng: random.Random, *, tickets: int, days: int, end: datetime) -> list[datetime]:
    """Ticket arrival times over ``days`` before ``end``: fewer at weekends and at night, slowly
    growing, with a delivery-week surge three weeks before the end (for later trend detection)."""
    start = end - timedelta(days=days)
    weights = []
    for day in range(days):
        moment = start + timedelta(days=day)
        weight = (0.55 if moment.weekday() >= 5 else 1.0) * (0.8 + 0.4 * day / days)
        if days - 24 <= day < days - 17:
            weight *= 1.8
        weights.append(weight)
    chosen = sorted(rng.choices(range(days), weights=weights, k=tickets))
    times = []
    for day in chosen:
        hour = min(max(rng.gauss(13, 3.5), 0), 23.99)
        times.append(start + timedelta(days=day, hours=hour))
    return sorted(times)


async def _permissions(session: AsyncSession, role_id: uuid.UUID) -> frozenset[str]:
    rows = await session.execute(
        select(Permission.key)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .where(role_permissions.c.role_id == role_id)
    )
    return frozenset(rows.scalars())


class SlugTakenError(Exception):
    """The demo organisation's slug is already used: nothing is written."""


async def create_world(
    session: AsyncSession,
    org_id: uuid.UUID,
    *,
    slug: str,
    password_hash: str,
    customers: int,
    at: datetime,
) -> World:
    """The demo organisation, its staff and customers, in the caller's transaction (``session``
    bound to ``org_id``). Raises SlugTakenError if the slug already exists."""
    session.add(
        Organization(
            id=org_id,
            name=DEMO_NAME,
            slug=slug,
            settings={"demo_data": True},
            created_at=at,
        )
    )
    try:
        await session.flush()
    except IntegrityError as error:  # RLS hides other organisations: the unique slug tells
        if "uq_organizations_slug" in str(error.orig):
            raise SlugTakenError(slug) from error
        raise
    seed_ticket_defaults(session, org_id, slug)
    roles = {
        role.key: role
        for role in (
            await session.scalars(select(Role).where(Role.organization_id.is_(None)))
        ).all()
    }
    permissions = {key: await _permissions(session, role.id) for key, role in roles.items()}

    def actor(user: User, role: str, speed: float = 1.0) -> Actor:
        context = TenantContext(org_id, user.id, role, uuid7(), 1, permissions[role])
        return Actor(user.id, context, speed)

    staff = []
    for name, local, role, speed in STAFF:
        user = User(
            id=uuid7(),
            organization_id=org_id,
            email=f"{local}@{slug}.{DEMO_DOMAIN}",
            password_hash=password_hash,
            full_name=name,
            role_id=roles[role].id,
        )
        session.add(user)
        staff.append(actor(user, role, speed))
    people = []
    for n in range(customers):
        first, last = FIRST_NAMES[n % len(FIRST_NAMES)], LAST_NAMES[n // len(FIRST_NAMES)]
        email = f"{first}.{last}.{n}@{DEMO_DOMAIN}".lower()
        user = User(
            id=uuid7(),
            organization_id=org_id,
            email=email,
            password_hash=password_hash,
            full_name=f"{first} {last}",
            role_id=roles["customer"].id,
        )
        session.add(user)
        await session.flush()
        session.add(
            Customer(
                id=uuid7(),
                organization_id=org_id,
                user_id=user.id,
                email=email,
                full_name=f"{first} {last}",
                created_at=at,
            )
        )
        people.append(actor(user, "customer"))
    await session.flush()
    categories = {row.key: row.id for row in (await session.scalars(select(TicketCategory))).all()}
    for priority, (first_response, resolution) in DEMO_SLA_POLICIES.items():
        session.add(
            SlaPolicy(
                id=uuid7(),
                organization_id=org_id,
                name=f"{priority.title()} priority",
                priority=priority,
                first_response_minutes=first_response,
                resolution_minutes=resolution,
            )
        )
    await session.flush()
    return World(org_id, categories, staff, people)


async def _version(session: AsyncSession, ticket_id: uuid.UUID) -> int:
    return (
        await session.execute(select(Ticket.version).where(Ticket.id == ticket_id))
    ).scalar_one()


async def replay_ticket(
    session: AsyncSession, world: World, rng: random.Random, created: datetime, end: datetime
) -> str:
    """One ticket's history up to ``end``; returns its final status. All random draws happen
    before any database call, so the history depends only on the generator's state."""
    category = _weighted(rng, {key: spec[0] for key, spec in CATALOGUE.items()})
    _, mean_resolution, texts = CATALOGUE[category]
    subject, description = rng.choice(texts)
    order = f"NW-{rng.randrange(10_000, 99_999)}"
    customer = rng.choice(world.customers)
    agent = rng.choices(world.staff, weights=[1, 4, 4, 3, 2])[0]
    priority = _weighted(rng, PRIORITY_WEIGHTS)
    speed = agent.speed
    plan: dict[str, Any] = {
        "category_given": rng.random() < 0.7,
        "set_priority": priority != "medium",
        "ignored": rng.random() < 0.04,
        "assign": timedelta(hours=rng.uniform(0.05, 1.5) * speed),
        "first_reply": _lognormal(rng, FIRST_RESPONSE_HOURS[priority] * speed),
        "pending": rng.random() < 0.3,
        "customer_reply": _lognormal(rng, 10),
        "escalate": rng.random() < (0.18 if priority == "critical" else 0.06),
        "escalate_after": _lognormal(rng, 4),
        "resolve": _lognormal(rng, mean_resolution * speed),
        "reopen": rng.random() < 0.07,
        "reopen_after": timedelta(hours=rng.uniform(6, 150)),
        "second_resolve": _lognormal(rng, 12 * speed),
        "rate": rng.random() < 0.65,
        "rate_after": timedelta(hours=rng.uniform(1, 40)),
        "rating_noise": rng.random(),
        "close": rng.random() < 0.35,
        "close_after": timedelta(hours=rng.uniform(2, 60)),
        "reply_text": rng.choice(AGENT_REPLIES),
        "resolution_text": rng.choice(RESOLUTION_REPLIES),
        "follow_up": rng.choice(CUSTOMER_FOLLOW_UPS),
        "reason": rng.choice(ESCALATION_REASONS),
    }
    clock = SimClock(created)
    as_customer = TicketService(session, customer.context, clock=clock)
    as_agent = TicketService(session, agent.context, clock=clock)
    ticket = await as_customer.create(
        subject=subject.format(o=order),
        description=description.format(o=order),
        category_id=world.categories[category] if plan["category_given"] else None,
    )
    tid = ticket.id

    def at(offset: timedelta) -> bool:
        """Move the clock forward by ``offset``; False when that is past the end."""
        if clock.now + offset >= end:
            return False
        clock.now += offset
        return True

    async def staff(action: Callable[..., Any], **kwargs: Any) -> Any:
        return await action(tid, await _version(session, tid), **kwargs)

    async def resolve(text: str) -> None:
        await as_agent.staff_message(tid, body=text, visibility="public")
        await staff(as_agent.change_status, target=sm.RESOLVED, reason=None)

    status = await _work(plan, at, staff, resolve, as_agent, as_customer, tid, agent.user_id,
                         priority, world.categories[category])  # fmt: skip
    await session.flush()
    world.counts[status] = world.counts.get(status, 0) + 1
    return status


async def _work(
    plan: dict[str, Any],
    at: Callable[[timedelta], bool],
    staff: Callable[..., Any],
    resolve: Callable[[str], Any],
    as_agent: TicketService,
    as_customer: TicketService,
    tid: uuid.UUID,
    agent_id: uuid.UUID,
    priority: str,
    category_id: uuid.UUID,
) -> str:
    """The ticket's steps in time order, stopping at the end of the simulated period."""
    if plan["ignored"] or not at(plan["assign"]):
        return sm.OPEN
    await staff(as_agent.assign, assignee=agent_id)
    changes: dict[str, Any] = {}
    if plan["set_priority"]:
        changes["priority"] = priority
    if not plan["category_given"]:
        changes["category_id"] = category_id
    await staff(as_agent.update, changes=changes)
    if not at(plan["first_reply"]):
        return sm.OPEN
    await staff(as_agent.change_status, target=sm.IN_PROGRESS, reason=None)
    await as_agent.staff_message(tid, body=plan["reply_text"], visibility="public")
    status = sm.IN_PROGRESS
    if plan["pending"]:
        await staff(as_agent.change_status, target=sm.PENDING, reason=None)
        if not at(plan["customer_reply"]):
            return sm.PENDING
        await as_customer.customer_reply(tid, body=plan["follow_up"])
    if plan["escalate"]:
        if not at(plan["escalate_after"]):
            return status
        await staff(as_agent.escalate, reason=plan["reason"])
        status = sm.ESCALATED
    if not at(plan["resolve"]):
        return status
    await resolve(plan["resolution_text"])
    total = plan["resolve"] + plan["first_reply"]
    if plan["reopen"] and plan["reopen_after"] < REOPEN_WINDOW:
        if not at(plan["reopen_after"]):
            return sm.RESOLVED
        await as_customer.reopen(tid, message=REOPEN_MESSAGES[0])
        if not at(plan["second_resolve"]):
            return sm.OPEN
        await staff(as_agent.change_status, target=sm.IN_PROGRESS, reason=None)
        await resolve(plan["resolution_text"])
        total += plan["second_resolve"] * 3  # reopened tickets disappoint
    if plan["rate"]:
        if not at(plan["rate_after"]):
            return sm.RESOLVED
        await as_customer.submit_feedback(tid, rating=_rating(total, plan["rating_noise"]),
                                          comment=None)  # fmt: skip
    if plan["close"]:
        if not at(plan["close_after"]):
            return sm.RESOLVED
        await as_customer.customer_close(tid)
        return sm.CLOSED
    return sm.RESOLVED


def _rating(total: timedelta, noise: float) -> int:
    """Faster help, happier customers, with noise: 5 to 1."""
    hours = total.total_seconds() / 3600
    base = 5 if hours < 12 else 4 if hours < 36 else 3 if hours < 96 else 2
    if noise < 0.15:
        base -= 1
    elif noise > 0.9:
        base += 1
    return min(max(base, 1), 5)


async def mark_notifications_read(session: AsyncSession, world: World, at: datetime) -> None:
    """The replayed history notified the staff hundreds of times; start them with a clear bell."""
    repository = NotificationRepository(session, world.staff[0].context)
    for member in world.staff:
        await repository.mark_read(member.user_id, None, now=at)
    await session.flush()


async def seed(
    database: Database,
    settings: Settings,
    *,
    slug: str = DEFAULT_SLUG,
    tickets: int = 400,
    days: int = 120,
    seed_value: int = 7,
    end: datetime | None = None,
    password: str | None = None,
) -> World | None:
    end = end or datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    if end.tzinfo is None:
        raise ValueError("end must be timezone-aware")
    if end > datetime.now(UTC):
        raise ValueError("end must not be in the future")
    rng = random.Random(seed_value)  # noqa: S311 - reproducible demo data, not security
    password_hash = PasswordHasher(settings).hash(password or secrets.token_urlsafe(18))
    start = end - timedelta(days=days)
    customers = max(10, min(tickets // 5, len(FIRST_NAMES) * len(LAST_NAMES)))
    # One transaction for everything: a failure part-way leaves nothing behind (the app role cannot
    # delete, so a half-seeded organisation could not be cleaned up or seeded again).
    org_id = uuid7()
    try:
        async with database.sessionmaker() as session:
            bind_tenant(session, org_id)
            async with session.begin():
                world = await create_world(session, org_id, slug=slug,
                                           password_hash=password_hash, customers=customers,
                                           at=start)  # fmt: skip
                for created in creation_times(rng, tickets=tickets, days=days, end=end):
                    await replay_ticket(session, world, rng, created, end)
                await mark_notifications_read(session, world, end)
    except SlugTakenError:
        return None
    return world


async def _main(args: argparse.Namespace) -> int:
    settings = get_settings()
    database = Database.from_settings(settings)
    if database is None:
        print("RESOLVEAI_DATABASE_URL is not set", file=sys.stderr)
        return 1
    password = os.environ.get("RESOLVEAI_DEMO_PASSWORD")
    generated = None if password else secrets.token_urlsafe(18)
    try:
        world = await seed(
            database,
            settings,
            slug=args.slug,
            tickets=args.tickets,
            days=args.days,
            seed_value=args.seed,
            end=args.end,
            password=password or generated,
        )
    finally:
        await database.dispose()
    if world is None:
        print(f"organisation {args.slug!r} already exists; nothing changed")
        return 0
    print(f"demo organisation {args.slug!r} ({DEMO_NAME}): {args.tickets} tickets")
    print("final statuses: " + ", ".join(f"{k} {v}" for k, v in sorted(world.counts.items())))
    print(
        f"staff log in at /login with org {args.slug!r}: "
        + ", ".join(f"{local}@{args.slug}.{DEMO_DOMAIN}" for _, local, _, _ in STAFF)
    )
    if generated:
        print(f"password (shown once): {generated}")
    return 0


def _end(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.modules.analytics.demo_seed")
    parser.add_argument("--slug", default=DEFAULT_SLUG)
    parser.add_argument("--tickets", type=int, default=400)
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--end", type=_end, default=None, help="ISO time; default: this hour")
    args = parser.parse_args(argv)
    if not 1 <= args.tickets <= 20_000 or not 7 <= args.days <= 730:
        parser.error("--tickets must be 1..20000 and --days 7..730")
    return asyncio.run(_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
