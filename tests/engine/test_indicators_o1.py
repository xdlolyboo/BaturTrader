"""Tests for public SymbolicReferenceStrategy, loader, and gated private O(1) indicators."""

from __future__ import annotations

from decimal import Decimal

import pytest

from common.contracts import MarketDataEvent, SentimentScoreEvent, Source, SuggestedAction
from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection
from engine.domain.sentiment import SentimentScore
from engine.strategies.loader import DEFAULT_STRATEGY_MODULE, load_strategy_factory
from engine.strategies.symbolic_stub import SymbolicReferenceStrategy, build_symbolic_strategies


def _make_bar(
    *,
    ts_ms: int = 1_772_668_800_000,
    high: str = "64100.00",
    low: str = "63950.00",
    close: str = "64050.00",
    volume: str = "1.25",
    vwap: str | None = "64020.00",
    source: Source = Source.SOURCE_OKX,
    symbol: str = "BTC/USDT",
) -> CanonicalBar:
    wire = MarketDataEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-111111111111",
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal(close),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal(volume),
        vwap=Decimal(vwap) if vwap is not None else None,
        source=source,
    )
    bar = CanonicalBar.from_wire(wire)
    assert bar is not None
    return bar


def test_public_symbolic_stub_and_dynamic_loader() -> None:
    factory = load_strategy_factory(DEFAULT_STRATEGY_MODULE)
    assert factory is build_symbolic_strategies

    strategies = factory()
    assert len(strategies) == 1
    strat = strategies[0]
    assert isinstance(strat, SymbolicReferenceStrategy)
    assert strat.name == "symbolic_reference_stub"

    bar = _make_bar()
    assert strat.on_bar(bar) is None
    assert strat._bars_seen["BTC/USDT"] == 1

    sent_wire = SentimentScoreEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-222222222222",
        source_id="news-1",
        symbol="BTC/USDT",
        timestamp_ms=1_772_668_800,  # legacy seconds -> normalized to ms
        raw_score=0.5,
        suggested_action=SuggestedAction.BULLISH_IMPULSE,
    )
    sent = SentimentScore.from_wire(sent_wire)
    assert sent is not None
    assert sent.timestamp == 1_772_668_800_000
    assert sent.base == "BTC"
    strat.on_sentiment(sent)
    assert "BTC" in strat._latest_sentiment

    strat.reset_symbol("BTC/USDT")
    assert "BTC/USDT" not in strat._bars_seen
    strat.reset()
    assert strat._latest_sentiment == {}

    with pytest.raises(ValueError):
        load_strategy_factory("invalid_spec_without_colon")


def test_private_o1_indicators_and_vwap_zero_volume() -> None:
    private_registry = pytest.importorskip("engine.strategies.private.registry")
    strategies = private_registry.build_strategy_set()
    names = {s.name for s in strategies}
    assert names == {"ema_crossover", "vwap_mean_reversion", "volatility_bands"}

    from engine.strategies.private.ema_crossover import EmaCrossoverStrategy
    from engine.strategies.private.vol_bands import VolatilityBandStrategy
    from engine.strategies.private.vwap_mean_reversion import VwapMeanReversionStrategy

    # 1. VWAP skips cleanly when wire_vwap is None and volume == 0.0
    vwap_strat = VwapMeanReversionStrategy(window=5, entry_z=1.5)
    zero_bar = _make_bar(volume="0", vwap=None)
    assert vwap_strat.on_bar(zero_bar) is None

    # 2. VWAP computes rolling z-score once window is filled with positive volume/vwap
    base_ts = 1_772_668_800_000
    for i in range(5):
        b = _make_bar(
            ts_ms=base_ts + i * 60_000,
            high="101.00",
            low="99.00",
            close=str(100.0 + (i % 2) * 0.2),
            volume="10.0",
            vwap="100.00",
        )
        vwap_strat.on_bar(b)
    shock_bar = _make_bar(
        ts_ms=base_ts + 5 * 60_000,
        high="95.00",
        low="90.00",
        close="90.00",
        volume="10.0",
        vwap="100.00",
    )
    vwap_sig = vwap_strat.on_bar(shock_bar)
    assert vwap_sig is not None
    assert vwap_sig.direction == SignalDirection.LONG

    # 3. Volatility bands trigger on extreme excursion after warmup
    vol_strat = VolatilityBandStrategy(window=5, num_std=1.5)
    for i in range(5):
        vol_strat.on_bar(
            _make_bar(
                ts_ms=base_ts + i * 60_000,
                high="101.00",
                low="99.00",
                close=str(100.0 + (0.5 if i % 2 == 0 else -0.5)),
                vwap=None,
            )
        )
    breakout = vol_strat.on_bar(
        _make_bar(
            ts_ms=base_ts + 5 * 60_000,
            high="120.00",
            low="115.00",
            close="120.00",
            vwap=None,
        )
    )
    assert breakout is not None
    assert breakout.direction == SignalDirection.SHORT

    # 4. EMA crossover fires after slow_span + 1 and 1-bar hysteresis confirmation
    ema_strat = EmaCrossoverStrategy(fast_span=3, slow_span=6)
    prices = [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 98.0, 103.0, 108.0, 112.0]
    signals = []
    for i, px in enumerate(prices):
        res = ema_strat.on_bar(
            _make_bar(
                ts_ms=base_ts + i * 60_000,
                high=f"{px + 1:.2f}",
                low=f"{px - 1:.2f}",
                close=f"{px:.2f}",
                vwap=None,
            )
        )
        if res is not None:
            signals.append(res)
    assert any(s.direction == SignalDirection.LONG for s in signals)
