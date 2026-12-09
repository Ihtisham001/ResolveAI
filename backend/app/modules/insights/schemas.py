"""Insights API responses and requests (P10-T3; API_DESIGN.md "Insights")."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

InsightStatus = Literal["new", "acknowledged", "dismissed"]
InsightType = Literal["volume_spike", "sentiment_shift", "resolution_time_increase"]


class DayRange(BaseModel):
    start: date
    end: date = Field(description="Inclusive local day")


class InsightScope(BaseModel):
    category_id: uuid.UUID | None = Field(description="None: all tickets")
    category_name: str | None


class InsightOut(BaseModel):
    id: uuid.UUID
    insight_type: InsightType
    metric: str
    scope: InsightScope
    current_period: DayRange
    baseline_period: DayRange
    current_value: float
    baseline_value: float
    change_pct: float | None
    score: float = Field(description="z-score (volume, sentiment) or standardised U (resolution)")
    narrative: str
    narrative_source: Literal["template", "llm"]
    detector_version: str
    status: InsightStatus
    created_at: datetime
    updated_at: datetime


class InsightDetailOut(InsightOut):
    evidence: dict[str, Any] = Field(
        description="The test, its statistics and thresholds, the daily series and the inbox "
        "filters that show the tickets behind it"
    )


class InsightStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: InsightStatus


class InsightRunOut(BaseModel):
    last_day: date = Field(description="The last complete local day examined")
    metric_rows: int
    insights_stored: int
