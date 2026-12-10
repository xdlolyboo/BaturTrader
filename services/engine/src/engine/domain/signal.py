"""In-process candidate signal model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from engine.domain.bar import normalize_timestamp_ms
from engine.domain.enums import SignalDirection


class SignalEvent(BaseModel):
    """In-process strategy candidate signal scoped to a single venue lane."""

    signal_id: str
    strategy_name: str
    symbol: str
    venue: str
    source: str
    direction: SignalDirection
    confidence: float = Field(ge=0.0, le=1.0)
    bar_timestamp: int
    bar_event_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("bar_timestamp", mode="before")
    @classmethod
    def _normalize_bar_ts(cls, v: int) -> int:
        return normalize_timestamp_ms(int(v))
