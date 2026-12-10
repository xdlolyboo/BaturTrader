"""Offline tests for strict Tier 2 LLM Pydantic v2 schema and context validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sentiment.llm.schema import LlmVerificationOutput, parse_llm_json, validate_against_context


def _valid_payload(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "is_confirmed_development": True,
        "is_unverified_fud_or_rumor": False,
        "source_credibility": "HIGH",
        "expected_duration": "MULTI_DAY",
        "legitimacy_score": 0.90,
        "urgency_weight": 0.85,
        "suggested_action": "BULLISH_IMPULSE",
        "rationale_short": "SEC issued formal approval order.",
        "entities": ["SEC", "ETH/USD"],
    }
    base.update(overrides)
    return base


def test_valid_llm_output_parses_cleanly() -> None:
    out = LlmVerificationOutput.model_validate(_valid_payload())
    assert out.suggested_action == "BULLISH_IMPULSE"
    assert out.legitimacy_score == 0.90


def test_extra_keys_rejected() -> None:
    with pytest.raises(ValidationError):
        LlmVerificationOutput.model_validate(_valid_payload(venue="binance_testnet"))


def test_confirmed_and_fud_mutually_exclusive() -> None:
    with pytest.raises(ValidationError):
        LlmVerificationOutput.model_validate(
            _valid_payload(
                is_confirmed_development=True,
                is_unverified_fud_or_rumor=True,
                suggested_action="IGNORE",
                legitimacy_score=0.1,
            )
        )


def test_low_credibility_cannot_emit_impulse_or_high_legitimacy() -> None:
    with pytest.raises(ValidationError):
        LlmVerificationOutput.model_validate(
            _valid_payload(
                is_confirmed_development=False,
                source_credibility="LOW",
                suggested_action="BULLISH_IMPULSE",
                legitimacy_score=0.80,
            )
        )
    with pytest.raises(ValidationError):
        LlmVerificationOutput.model_validate(
            _valid_payload(
                is_confirmed_development=False,
                source_credibility="LOW",
                suggested_action="IGNORE",
                legitimacy_score=0.55,
            )
        )


def test_impulse_requires_legitimacy_at_least_0_50() -> None:
    with pytest.raises(ValidationError):
        LlmVerificationOutput.model_validate(_valid_payload(legitimacy_score=0.45))


def test_polarity_flip_rejected_without_confirmed_development() -> None:
    out = LlmVerificationOutput.model_validate(
        _valid_payload(
            is_confirmed_development=False,
            is_unverified_fud_or_rumor=False,
            source_credibility="MEDIUM",
            suggested_action="BEARISH_IMPULSE",
            legitimacy_score=0.60,
        )
    )
    with pytest.raises(ValueError, match="flips CryptoBERT polarity"):
        validate_against_context(out, cryptobert_polarity=0.80)


def test_stale_news_downgraded_to_no_trade_overlay() -> None:
    out = LlmVerificationOutput.model_validate(_valid_payload())
    checked = validate_against_context(out, cryptobert_polarity=0.85, is_stale=True)
    assert checked.suggested_action == "NO_TRADE_OVERLAY"
    assert checked.urgency_weight <= 0.20


def test_parse_llm_json_strips_fences() -> None:
    raw = '```json\n{"is_confirmed_development": false, "is_unverified_fud_or_rumor": true, "source_credibility": "LOW", "expected_duration": "UNKNOWN", "legitimacy_score": 0.1, "urgency_weight": 0.1, "suggested_action": "IGNORE", "rationale_short": "Rumor.", "entities": []}\n```'
    parsed = parse_llm_json(raw)
    assert parsed.suggested_action == "IGNORE"
