"""Strict Pydantic v2 schema and enum-collapse mapping for Tier 2 LLM verification."""

from __future__ import annotations

import json
import math
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from common.contracts import SuggestedAction

SourceCredibility = Literal["HIGH", "MEDIUM", "LOW", "UNKNOWN"]
ExpectedDuration = Literal["INTRADAY", "MULTI_DAY", "STRUCTURAL", "UNKNOWN"]
InternalSuggestedAction = Literal[
    "BULLISH_IMPULSE",
    "BEARISH_IMPULSE",
    "ATTENUATE_LONG",
    "ATTENUATE_SHORT",
    "NO_TRADE_OVERLAY",
    "IGNORE",
]

BUS_ACTION: dict[str, SuggestedAction] = {
    "BULLISH_IMPULSE": SuggestedAction.SUGGESTED_ACTION_BULLISH_IMPULSE,
    "BEARISH_IMPULSE": SuggestedAction.SUGGESTED_ACTION_BEARISH_IMPULSE,
    "ATTENUATE_LONG": SuggestedAction.SUGGESTED_ACTION_ATTENUATE,
    "ATTENUATE_SHORT": SuggestedAction.SUGGESTED_ACTION_ATTENUATE,
    "NO_TRADE_OVERLAY": SuggestedAction.SUGGESTED_ACTION_NONE,
}


def collapse_suggested_action(internal_action: str) -> SuggestedAction | None:
    """Map internal LLM SuggestedAction to wire enum; return None for IGNORE (never publish)."""
    if internal_action == "IGNORE":
        return None
    if internal_action not in BUS_ACTION:
        raise ValueError(f"Unknown internal suggested_action: {internal_action!r}")
    return BUS_ACTION[internal_action]


class LlmVerificationOutput(BaseModel):
    """Strict Tier 2 structured verification output (additionalProperties=false)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    is_confirmed_development: bool
    is_unverified_fud_or_rumor: bool
    source_credibility: SourceCredibility
    expected_duration: ExpectedDuration
    legitimacy_score: float = Field(ge=0.0, le=1.0)
    urgency_weight: float = Field(ge=0.0, le=1.0)
    suggested_action: InternalSuggestedAction
    rationale_short: str = Field(max_length=280)
    entities: list[str] = Field(default_factory=list)

    @field_validator("legitimacy_score", "urgency_weight")
    @classmethod
    def _check_finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("Score must be finite")
        return v

    @model_validator(mode="after")
    def _check_semantic_invariants(self) -> Self:
        if self.is_confirmed_development and self.is_unverified_fud_or_rumor:
            raise ValueError(
                "is_confirmed_development and is_unverified_fud_or_rumor cannot both be true"
            )
        if self.source_credibility == "LOW" or self.is_unverified_fud_or_rumor:
            if self.suggested_action not in {"IGNORE", "NO_TRADE_OVERLAY"}:
                raise ValueError(
                    "LOW credibility or unverified FUD/rumor must set suggested_action to IGNORE or NO_TRADE_OVERLAY"
                )
            if self.legitimacy_score > 0.40:
                raise ValueError(
                    "LOW credibility or unverified FUD/rumor must have legitimacy_score <= 0.40"
                )
        if (
            self.suggested_action in {"BULLISH_IMPULSE", "BEARISH_IMPULSE"}
            and self.legitimacy_score < 0.50
        ):
            raise ValueError("Impulse action requires legitimacy_score >= 0.50")
        return self


def parse_llm_json(raw_text: str) -> LlmVerificationOutput:
    """Parse raw model text (stripping optional markdown code fences) and validate strictly."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    data = json.loads(cleaned)
    return LlmVerificationOutput.model_validate(data)


def validate_against_context(
    output: LlmVerificationOutput,
    *,
    cryptobert_polarity: float,
    is_stale: bool = False,
) -> LlmVerificationOutput:
    """Enforce contextual polarity-flip and staleness rules on a parsed LLM output."""
    flips_bull_to_bear = (
        cryptobert_polarity > 0 and output.suggested_action == "BEARISH_IMPULSE"
    )
    flips_bear_to_bull = (
        cryptobert_polarity < 0 and output.suggested_action == "BULLISH_IMPULSE"
    )
    if (flips_bull_to_bear or flips_bear_to_bull) and (
        not output.is_confirmed_development or not output.rationale_short.strip()
    ):
        raise ValueError(
            "suggested_action flips CryptoBERT polarity without is_confirmed_development=True and factual rationale"
        )

    if is_stale and output.suggested_action != "IGNORE":
        return output.model_copy(
            update={
                "urgency_weight": min(output.urgency_weight, 0.20),
                "suggested_action": "NO_TRADE_OVERLAY",
            }
        )
    return output
