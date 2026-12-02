"""Per-organisation ticket defaults (P3-T2, D-P3T2-3, D-P3T2-4).

``seed_ticket_defaults`` runs in the organisation-creation transaction: the 8 default categories
(docs/AI_ML_STRATEGY.md) and the ticket number sequence. Migration 0003 backfills the same data
for organisations created before it, with its own frozen copy of these values.
"""

import re
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.modules.tickets.models import TicketCategory, TicketSequence

# (key, name); the key doubles as the ML label the classifier will predict (Phase 5).
DEFAULT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("payment_issues", "Payment Issues"),
    ("delivery_issues", "Delivery Issues"),
    ("refund_requests", "Refund Requests"),
    ("account_access", "Account Access"),
    ("subscription_issues", "Subscription Issues"),
    ("general_enquiries", "General Enquiries"),
    ("technical_problems", "Technical Problems"),
    ("product_complaints", "Product Complaints"),
)

MAX_PREFIX_LENGTH = 10
FALLBACK_PREFIX = "TKT"  # a slug of only hyphens has no letters or digits to use


def reference_prefix(slug: str) -> str:
    """``acme-support`` -> ``ACMESUPPOR``: letters and digits of the slug, upper case, <= 10."""
    prefix = re.sub(r"[^A-Z0-9]", "", slug.upper())[:MAX_PREFIX_LENGTH]
    return prefix or FALLBACK_PREFIX


def format_reference(prefix: str, number: int) -> str:
    """``ACME-000123``; numbers past 999999 simply get longer."""
    return f"{prefix}-{number:06d}"


def seed_ticket_defaults(session: AsyncSession, organization_id: uuid.UUID, slug: str) -> None:
    """Add the defaults to ``session`` (the caller flushes/commits with the organisation)."""
    session.add_all(
        TicketCategory(
            id=uuid7(), organization_id=organization_id, key=key, name=name, ml_label=key
        )
        for key, name in DEFAULT_CATEGORIES
    )
    session.add(TicketSequence(organization_id=organization_id, prefix=reference_prefix(slug)))
