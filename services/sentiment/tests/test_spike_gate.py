"""Offline tests for neutral/noise drop and rolling-window cluster spike gate."""

from __future__ import annotations

from sentiment.models import BertScore
from sentiment.nlp.spike_gate import SpikeGate


def test_neutral_and_weak_polarity_dropped_from_publish() -> None:
    gate = SpikeGate(min_abs_polarity=0.25, llm_polarity_threshold=0.70, volume_spike_n=5)
    neutral = BertScore(label="Neutral", polarity=0.05, p_bearish=0.10, p_neutral=0.75, p_bullish=0.15)
    decision = gate.evaluate(neutral, bases=("BTC",), source="rss", now=1000.0)
    assert decision.drop_from_publish is True
    assert decision.needs_llm is False
    assert decision.is_extreme is False


def test_moderate_directional_publishes_without_llm() -> None:
    gate = SpikeGate(min_abs_polarity=0.25, llm_polarity_threshold=0.70, volume_spike_n=5)
    mod = BertScore(label="Bullish", polarity=0.45, p_bearish=0.10, p_neutral=0.35, p_bullish=0.55)
    decision = gate.evaluate(mod, bases=("ETH",), source="rss", now=1000.0)
    assert decision.drop_from_publish is False
    assert decision.needs_llm is False
    assert decision.is_extreme is False


def test_extreme_polarity_requires_llm() -> None:
    gate = SpikeGate(min_abs_polarity=0.25, llm_polarity_threshold=0.70, volume_spike_n=5)
    ext = BertScore(label="Bearish", polarity=-0.82, p_bearish=0.88, p_neutral=0.06, p_bullish=0.06)
    decision = gate.evaluate(ext, bases=("BTC",), source="rss", now=1000.0)
    assert decision.is_extreme is True
    assert decision.needs_llm is True
    assert decision.drop_from_publish is False


def test_rolling_volume_spike_triggers_llm_on_nth_same_direction() -> None:
    gate = SpikeGate(
        min_abs_polarity=0.25,
        llm_polarity_threshold=0.70,
        volume_window_sec=300,
        volume_spike_n=5,
    )
    mod = BertScore(label="Bullish", polarity=0.40, p_bearish=0.10, p_neutral=0.40, p_bullish=0.50)

    for i in range(4):
        d = gate.evaluate(mod, bases=("BTC",), source="rss", now=1000.0 + i * 10)
        assert d.is_volume_spike is False
        assert d.needs_llm is False

    # 5th bullish item within 300s triggers cluster spike
    fifth = gate.evaluate(mod, bases=("BTC",), source="rss", now=1050.0)
    assert fifth.is_volume_spike is True
    assert fifth.needs_llm is True
    assert fifth.drop_from_publish is False


def test_rolling_window_expires_old_observations() -> None:
    gate = SpikeGate(
        min_abs_polarity=0.25,
        llm_polarity_threshold=0.70,
        volume_window_sec=300,
        volume_spike_n=3,
    )
    mod = BertScore(label="Bearish", polarity=-0.40, p_bearish=0.50, p_neutral=0.40, p_bullish=0.10)
    gate.evaluate(mod, bases=("ETH",), source="rss", now=100.0)
    gate.evaluate(mod, bases=("ETH",), source="rss", now=110.0)
    # Jump past 300s window -> prior 2 items expired
    third = gate.evaluate(mod, bases=("ETH",), source="rss", now=500.0)
    assert third.is_volume_spike is False
    assert third.needs_llm is False


def test_low_quality_pre_drop_never_triggers_llm() -> None:
    gate = SpikeGate()
    ext = BertScore(label="Bearish", polarity=-0.90, p_bearish=0.95, p_neutral=0.0, p_bullish=0.05)
    decision = gate.evaluate(ext, bases=("ETH",), source="reddit", quality_flag="low", now=100.0)
    assert decision.drop_from_publish is True
    assert decision.needs_llm is False
