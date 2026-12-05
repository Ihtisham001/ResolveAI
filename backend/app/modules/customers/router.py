"""Customers for staff (P4-T3b, FR-2.12; API_DESIGN.md §2 "Customers").

``GET /customers/{id}`` gives agents and admins (``tickets.read.all``) a customer's contact
details, ticket counts and past CSAT. Their tickets come from ``GET /tickets?customer_id=``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.modules.auth.dependencies import CurrentContext, TenantDb, require
from app.modules.customers.schemas import CustomerProfile
from app.modules.customers.service import CustomerProfileService

router = APIRouter(tags=["customers"])


def get_service(db: TenantDb, context: CurrentContext) -> CustomerProfileService:
    return CustomerProfileService(db, context)


Service = Annotated[CustomerProfileService, Depends(get_service)]


@router.get(
    "/customers/{customer_id}",
    response_model=CustomerProfile,
    dependencies=[require("tickets.read.all")],
    summary="A customer's profile: contact details, ticket counts and past CSAT (FR-2.12)",
)
async def get_customer(customer_id: uuid.UUID, service: Service) -> CustomerProfile:
    return await service.profile(customer_id)
