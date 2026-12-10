"""In-process normalized sentiment model."""

from __future__ import annotations

from common.contracts import SentimentScoreEvent
from pydantic import BaseModel, Field

from engine.domain.bar import normalize_timestamp_ms
from engine.domain.enums import SuggestedAction

ACTION_MAP: dict[str, SuggestedAction] = {
    "BULLISH_IMPULSE": SuggestedAction.BULLISH_IMPULSE,
    "SUGGESTED_ACTION_BULLISH_IMPULSE": SuggestedAction.BULLISH_IMPULSE,
    "2": SuggestedAction.BULLISH_IMPULSE,
    "BEARISH_IMPULSE": SuggestedAction.BEARISH_IMPULSE,
    "SUGGESTED_ACTION_BEARISH_IMPULSE": SuggestedAction.BEARISH_IMPULSE,
    "3": SuggestedAction.BEARISH_IMPULSE,
    "ATTENUATE": SuggestedAction.NEUTRAL,
    "SUGGESTED_ACTION_ATTENUATE": SuggestedAction.NEUTRAL,
    "4": SuggestedAction.NEUTRAL,
    "NONE": SuggestedAction.NEUTRAL,
    "SUGGESTED_ACTION_NONE": SuggestedAction.NEUTRAL,
    "1": SuggestedAction.NEUTRAL,
    "UNSPECIFIED": SuggestedAction.NEUTRAL,
    "SUGGESTED_ACTION_UNSPECIFIED": SuggestedAction.NEUTRAL,
    "0": SuggestedAction.NEUTRAL,
    "NEUTRAL": SuggestedAction.NEUTRAL,
}


def _extract_base(symbol: str) -> str:
    clean = symbol.split("@", 1)[0].strip()
    return clean.split("/", 1)[0].upper()


class SentimentScore(BaseModel):
    """Normalized in-process sentiment snapshot keyed by canonical base asset."""

    event_id: str
    timestamp: int
    symbol: str
    base: str
    headline: str | None = None
    cryptobert_polarity: float = Field(ge=-1.0, le=1.0)
    llm_verified: bool = False
    legitimacy_score: float = Field(default=0.0, ge=0.0, le=1.0)
    urgency_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    suggested_action: SuggestedAction = SuggestedAction.NEUTRAL

    @classmethod
    def from_wire(cls, ev: SentimentScoreEvent) -> SentimentScore | None:
        raw_sym = (ev.symbol or "").split("@", 1)[0].strip().upper()
        base = _extract_base(raw_sym)
        if not base or base == "UNKNOWN":
            return None

        ts = normalize_timestamp_ms(int(ev.timestamp_ms))
        if ts <= 0:
            return None

        raw_action = ev.suggested_action
        action_key = (
            raw_action.name if hasattr(raw_action, "name") else str(raw_action)
        ).strip().upper()
        action = ACTION_MAP.get(action_key, SuggestedAction.NEUTRAL)

        polarity = float(ev.raw_score)
        return cls(
            event_id=str(ev.event_id),
            timestamp=ts,
            symbol=raw_sym,
            base=base,
            headline=ev.headline or None,
            cryptobert_polarity=max(-1.0, min(1.0, polarity)),
            llm_verified=bool(ev.llm_verified or ev.legit_flag),
            legitimacy_score=float(ev.legitimacy_score or 0.0),
            urgency_weight=float(ev.urgency_weight or 0.0),
            suggested_action=action,
        )
