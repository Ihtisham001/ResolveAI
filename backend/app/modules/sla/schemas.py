"""SLA policy requests and responses (P9-T1)."""

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.modules.sla.models import MAX_MINUTES
from app.modules.tickets.schemas import Priority

PolicyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Minutes = Annotated[int, Field(ge=1, le=MAX_MINUTES)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SlaPolicyCreate(_Request):
    name: PolicyName
    priority: Priority
    category_id: uuid.UUID | None = None
    first_response_minutes: Minutes
    resolution_minutes: Minutes

    @model_validator(mode="after")
    def _resolution_after_first_response(self) -> Self:
        if self.resolution_minutes <= self.first_response_minutes:
            raise ValueError("resolution_minutes must be longer than first_response_minutes")
        return self


class SlaPolicyUpdate(_Request):
    """Changes apply to tickets created or re-prioritised afterwards, not to existing due times."""

    name: PolicyName | None = None
    first_response_minutes: Minutes | None = None
    resolution_minutes: Minutes | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_dump(exclude_none=True):
            raise ValueError("provide at least one field to change")
        return self


class SlaPolicyOut(BaseModel):
    id: uuid.UUID
    name: str
    priority: Priority
    category_id: uuid.UUID | None
    first_response_minutes: int
    resolution_minutes: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
