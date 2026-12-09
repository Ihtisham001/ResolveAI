"""Workload, agent profile and assignment-setting requests and responses (P9-T3)."""

import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SkillIn(_Request):
    category_id: uuid.UUID
    proficiency: Annotated[int, Field(ge=1, le=5)] = 3


class AgentProfileUpdate(_Request):
    """Replaces the whole profile: capacity, availability and the full set of skills."""

    max_open_tickets: Annotated[int, Field(ge=1, le=500)]
    is_available: bool
    skills: Annotated[list[SkillIn], Field(max_length=100)] = []


class SkillOut(BaseModel):
    category_id: uuid.UUID
    proficiency: int


class WorkloadRow(BaseModel):
    user_id: uuid.UUID
    full_name: str
    role: str
    has_profile: bool = Field(
        description="False: the defaults apply (agents available, admins not)"
    )
    is_available: bool
    max_open_tickets: int
    open_tickets: int
    at_risk: int = Field(description="Open tickets whose next SLA target is at risk")
    breached: int = Field(description="Open tickets whose next SLA target is overdue")
    skills: list[SkillOut]


class AssignmentSettings(BaseModel):
    auto_assign_enabled: bool


class AssignmentSettingsUpdate(_Request):
    auto_assign_enabled: bool
