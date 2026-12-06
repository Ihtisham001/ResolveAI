"""API shapes for ticket analyses and AI settings (P5-T8, API_DESIGN "AI triage")."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.ai_triage.service import MAX_THRESHOLD, MIN_THRESHOLD
from app.modules.similarity import settings as dup
from app.modules.tickets.schemas import CategoryRef


class ModelRef(BaseModel):
    name: str
    version: str


class ScoredCategory(BaseModel):
    label: str
    probability: float
    # The organisation's active category with this ML label, if exactly one exists.
    category: CategoryRef | None


class CategorySuggestion(BaseModel):
    label: str
    confidence: float
    needs_review: bool
    review_threshold: float | None
    category: CategoryRef | None
    top_k: list[ScoredCategory]


class SentimentResult(BaseModel):
    label: Literal["negative", "neutral", "positive"]
    score: float = Field(description="Polarity: P(positive) - P(negative), from -1 to 1")
    confidence: float


class AnalysisModels(BaseModel):
    classification: ModelRef | None
    sentiment: ModelRef | None


class AiAnalysis(BaseModel):
    id: uuid.UUID
    status: Literal["success", "partial", "failed"]
    reason: Literal["created", "sweep", "manual"]
    category: CategorySuggestion | None
    sentiment: SentimentResult | None
    models: AnalysisModels
    error: str | None
    latency_ms: int
    created_at: datetime


PriorityLevel = Literal["low", "medium", "high", "critical"]


class PriorityReason(BaseModel):
    code: Literal[
        "category", "security", "urgency", "sentiment", "repeat_contacts", "duplicate_cluster"
    ]
    points: int
    detail: str = Field(description="The category label, the matched terms, or the count")


class PriorityRecommendation(BaseModel):
    """P6-T4: computed when read from the latest analysis and current signals; never applied
    without an agent (FR-4.2 to FR-4.4)."""

    analysis_id: uuid.UUID
    level: PriorityLevel
    score: int
    reasons: list[PriorityReason]
    notes: list[str] = Field(description="Signals that could not be computed")
    capped_by_sentiment_rule: bool = Field(
        description="Sentiment alone would have raised it above Medium (FR-4.4)"
    )
    rules_version: str


class TicketAiAnalyses(BaseModel):
    """``state`` is ``pending`` until the first analysis is stored (D-P5T8-1)."""

    ticket_id: uuid.UUID
    state: Literal["pending", "analysed"]
    latest: AiAnalysis | None
    history: list[AiAnalysis] = Field(
        description="Every analysis, newest first, with ?all=true; otherwise empty"
    )
    priority: PriorityRecommendation | None = Field(
        default=None, description="Recommended priority with reasons, once analysed (P6-T4)"
    )


class RerunQueued(BaseModel):
    queued: bool = Field(description="False if a run for this ticket was already queued")


class ApplyPriority(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID
    level: PriorityLevel = Field(description="The recommended level the agent saw")


class ApplyAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_id: uuid.UUID


Threshold = Annotated[float, Field(ge=MIN_THRESHOLD, le=MAX_THRESHOLD)]
DuplicateThreshold = Annotated[float, Field(ge=dup.MIN_THRESHOLD, le=dup.MAX_THRESHOLD)]


class AiSettings(BaseModel):
    auto_apply_ai_category: bool = Field(
        description="Set the AI's category on uncategorised tickets when confident enough"
    )
    ai_confidence_threshold: float = Field(
        description="Below this confidence an analysis needs review and is never auto-applied"
    )
    duplicate_suggestions_enabled: bool = Field(
        description="Flag similar tickets at or above duplicate_threshold as possible duplicates"
    )
    duplicate_threshold: float = Field(
        description="Cosine similarity for a possible-duplicate hint (0.70 to 0.99). The default "
        "0.95 is a starting point, not a validated duplicate-detection threshold"
    )


class AiSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_apply_ai_category: bool | None = None
    ai_confidence_threshold: Threshold | None = None
    duplicate_suggestions_enabled: bool | None = None
    duplicate_threshold: DuplicateThreshold | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one setting to change")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self
