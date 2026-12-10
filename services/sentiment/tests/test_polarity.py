"""Offline tests for CryptoBERT 3-class softmax -> [-1.0, +1.0] polarity mapping."""

from __future__ import annotations

import pytest

from sentiment.nlp.cryptobert import polarity_from_probs, score_from_probs


def test_polarity_bullish_and_bearish() -> None:
    bull = polarity_from_probs({"Bearish": 0.05, "Neutral": 0.10, "Bullish": 0.85})
    bear = polarity_from_probs({"Bearish": 0.90, "Neutral": 0.05, "Bullish": 0.05})
    assert bull == pytest.approx(0.80)
    assert bear == pytest.approx(-0.85)


def test_polarity_asymmetric_neutral_does_not_collapse_to_zero() -> None:
    # Neutral is argmax (0.45), but Bullish (0.40) >> Bearish (0.15) -> +0.25, not 0.0
    score = score_from_probs({"Bearish": 0.15, "Neutral": 0.45, "Bullish": 0.40})
    assert score.label == "Neutral"
    assert score.polarity == pytest.approx(0.25)


def test_polarity_clamped_to_unit_interval() -> None:
    assert polarity_from_probs({"Bullish": 1.5, "Bearish": 0.0}) == 1.0
    assert polarity_from_probs({"Bullish": 0.0, "Bearish": 1.5}) == -1.0
