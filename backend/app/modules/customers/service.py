"""Customer profile for staff (P4-T3b, FR-2.12).

The router requires ``tickets.read.all`` (agents and admins). A customer of another organisation
answers 404 like a missing one: every query starts from the organisation-scoped repository, and
RLS applies underneath.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import TenantContext
from app.modules.customers.repository import CustomerRepository
from app.modules.customers.schemas import Csat, CustomerProfile, RecentRating, TicketCounts
from app.modules.tickets.repository import CustomerFeedbackRepository, TicketRepository

RECENT_RATINGS = 5
RESOLVED_STATUSES = frozenset({"resolved", "closed"})


class CustomerProfileService:
    def __init__(self, session: AsyncSession, context: TenantContext) -> None:
        self._customers = CustomerRepository(session, context)
        self._tickets = TicketRepository(session, context)
        self._feedback = CustomerFeedbackRepository(session, context)

    async def profile(self, customer_id: uuid.UUID) -> CustomerProfile:
        customer = await self._customers.get_or_404(customer_id)
        counts = await self._tickets.status_counts(customer.id)
        ratings, satisfied, average = await self._feedback.summary(customer.id)
        recent = await self._feedback.recent(customer.id, limit=RECENT_RATINGS)
        resolved = sum(n for status, n in counts.items() if status in RESOLVED_STATUSES)
        total = sum(counts.values())
        return CustomerProfile(
            id=customer.id,
            full_name=customer.full_name,
            email=customer.email,
            phone=customer.phone,
            external_ref=customer.external_ref,
            has_portal_account=customer.user_id is not None,
            created_at=customer.created_at,
            tickets=TicketCounts(total=total, open=total - resolved, resolved=resolved),
            csat=Csat(
                ratings=ratings,
                satisfied=satisfied,
                average=round(average, 2) if average is not None else None,
                recent=[
                    RecentRating(
                        ticket_id=ticket_id,
                        reference=reference,
                        subject=subject,
                        rating=feedback.rating,
                        comment=feedback.comment,
                        created_at=feedback.created_at,
                    )
                    for feedback, ticket_id, reference, subject in recent
                ],
            ),
        )
