"""API shapes for reply suggestions (P7-T5, API_DESIGN "Knowledge base & RAG")."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Outcome = Literal["answered", "insufficient_context", "llm_unavailable"]
Status = Literal["generated", "used", "discarded"]


class SuggestionSource(BaseModel):
    number: int = Field(description="The [n] the draft cites")
    article_id: uuid.UUID
    title: str
    heading_path: str
    snippet: str
    similarity: float | None


class SuggestionValidation(BaseModel):
    ok: bool = Field(description="No invalid citation and no uncited policy-like sentence")
    cited: list[int]
    invalid_citations: list[int] = Field(description="Cited numbers with no such source")
    uncited_claims: list[str] = Field(
        description="Sentences with numbers, money or durations that cite no source"
    )


class ReplySuggestion(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    outcome: Outcome
    draft: str | None = Field(description="Never sent by the system; the agent decides")
    message: str = Field(description="What to tell the agent about this outcome")
    sources: list[SuggestionSource]
    validation: SuggestionValidation | None
    model: str
    prompt_version: str
    status: Status
    sent_message_id: uuid.UUID | None
    latency_ms: int
    created_at: datetime


class SuggestionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["used", "discarded"]
    message_id: uuid.UUID | None = Field(
        default=None, description="The reply the agent sent from this draft (required for used)"
    )

    @model_validator(mode="after")
    def _used_needs_message(self) -> "SuggestionDecision":
        if (self.status == "used") != (self.message_id is not None):
            raise ValueError("message_id is required for used, and only for used")
        return self
