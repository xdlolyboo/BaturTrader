"""Tests for 1:1 source->venue routing, per-venue state isolation, and shared sentiment."""

from __future__ import annotations

from decimal import Decimal

import pytest

from common.contracts import (
    MarketDataEvent,
    SentimentScoreEvent,
    Source,
    StreamEnvelope,
    SuggestedAction,
)
from engine.config import EngineSettings
from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection, VenueId
from engine.domain.sentiment import SentimentScore
from engine.domain.signal import SignalEvent
from engine.loop.engine import EngineLoop
from engine.strategies.base import BaseStrategy


class _TestAlwaysSignalStrategy(BaseStrategy):
    """Test-only strategy emitting LONG on bar 1 and SHORT on bar 2+ per symbol."""

    name = "test_always_signal"
    warmup_bars = 1

    def __init__(self) -> None:
        self.bars_seen: dict[str, int] = {}
        self.sentiments: dict[str, SentimentScore] = {}

    def on_bar(self, bar: CanonicalBar) -> SignalEvent | None:
        count = self.bars_seen.get(bar.symbol, 0) + 1
        self.bars_seen[bar.symbol] = count
        direction = SignalDirection.LONG if count == 1 else SignalDirection.SHORT
        return SignalEvent(
            signal_id="pending",
            strategy_name=self.name,
            symbol=bar.symbol,
            venue="pending",
            source=bar.source,
            direction=direction,
            confidence=0.80,
            bar_timestamp=bar.timestamp,
            bar_event_id=bar.event_id,
        )

    def on_sentiment(self, sentiment: SentimentScore) -> None:
        self.sentiments[sentiment.base] = sentiment


@pytest.mark.asyncio
async def test_per_venue_bar_isolation(fake_redis, fake_db_pool) -> None:
    from common.leader import LeaderElector

    settings = EngineSettings(
        trading_mode="paper",
        ops_control_token="test-ops-token",
        fusion_enabled=True,
    )
    leader = LeaderElector(fake_redis, key="lease:engine", ttl_ms=15_000, instance_id="iso-1")
    await leader.acquire()

    loop = EngineLoop(
        settings=settings,
        redis_client=fake_redis,
        db_pool=fake_db_pool,  # type: ignore[arg-type]
        leader=leader,
    )
    # Replace strategies on each lane with independent instances of _TestAlwaysSignalStrategy
    for lane in loop.lanes.values():
        lane.strategies = [_TestAlwaysSignalStrategy()]

    # Shared sentiment for ETH (published once on sentiment.scores)
    sent_ev = SentimentScoreEvent(
        event_id="99999999-1111-5111-8111-111111111111",
        source_id="src-1",
        symbol="ETH/USD",
        timestamp_ms=1_772_668_800_000,
        raw_score=0.8,
        legit_flag=True,
        legitimacy_score=0.9,
        urgency_weight=0.8,
        llm_verified=True,
        suggested_action=SuggestedAction.BULLISH_IMPULSE,
    )
    assert await loop.handle_sentiment(sent_ev) is True

    # Feed one bar per venue: OKX, BINANCE, BYBIT (BTC/USDT), ALPACA (BTC/USD)
    bars = [
        (Source.SOURCE_OKX, "BTC/USDT", "3b9d72b0-5d0a-5e1c-8c1a-000000000007", VenueId.OKX_DEMO),
        (Source.SOURCE_BINANCE, "BTC/USDT", "3b9d72b0-5d0a-5e1c-8c1a-000000000005", VenueId.BINANCE_TESTNET),
        (Source.SOURCE_BYBIT, "BTC/USDT", "3b9d72b0-5d0a-5e1c-8c1a-000000000006", VenueId.BYBIT_TESTNET),
        (Source.SOURCE_ALPACA, "BTC/USD", "3b9d72b0-5d0a-5e1c-8c1a-000000000001", VenueId.ALPACA_PAPER),
    ]
    for idx, (src, sym, eid, _venue) in enumerate(bars):
        wire_bar = MarketDataEvent(
            event_id=eid,
            symbol=sym,
            timestamp_ms=1_772_668_800_000 + idx * 60_000,
            timeframe="1Min",
            open=Decimal("64000.00"),
            high=Decimal("64100.00"),
            low=Decimal("63900.00"),
            close=Decimal("64050.00"),
            volume=Decimal("2.0"),
            source=src,
        )
        assert await loop.handle_bar(wire_bar) is True

    # Legacy stream 'orders.requests' must NEVER exist
    assert await fake_redis.xlen("orders.requests") == 0

    # Each venue stream received exactly 1 OrderRequestEvent tagged with its own venue
    client_order_ids: set[str] = set()
    for _src, sym, _eid, venue in bars:
        stream = f"orders.requests.{venue.value}"
        entries = await fake_redis.xrange(stream)
        assert len(entries) == 1
        _entry_id, fields = entries[0]
        order = StreamEnvelope.model_validate(fields).unwrap()
        assert order.venue == venue.value
        assert order.symbol == sym
        client_order_ids.add(order.client_order_id)

    # All 4 client_order_ids are globally distinct (even for BTC/USDT at different venues)
    assert len(client_order_ids) == 4

    # Alpaca BTC/USD bar never mutated Binance strategy state
    alpaca_strat = loop.lanes[VenueId.ALPACA_PAPER].strategies[0]
    binance_strat = loop.lanes[VenueId.BINANCE_TESTNET].strategies[0]
    assert isinstance(alpaca_strat, _TestAlwaysSignalStrategy)
    assert isinstance(binance_strat, _TestAlwaysSignalStrategy)
    assert "BTC/USD" in alpaca_strat.bars_seen
    assert "BTC/USD" not in binance_strat.bars_seen

    # Alpaca holds a long; Binance holds 0 -> bar 2 on Binance emitting SHORT must NOT publish SELL
    loop.lanes[VenueId.ALPACA_PAPER].portfolio.positions["BTC/USD"] = (
        loop.lanes[VenueId.ALPACA_PAPER].portfolio.positions.get("BTC/USD")
        or __import__("engine.state.portfolio_view", fromlist=["SymbolPosition"]).SymbolPosition(
            symbol="BTC/USD", qty=Decimal("0.01"), avg_entry_price=Decimal(64000), cost_basis=Decimal(640)
        )
    )
    binance_bar2 = MarketDataEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-000000000055",
        symbol="BTC/USDT",
        timestamp_ms=1_772_668_920_000,
        timeframe="1Min",
        open=Decimal("64050.00"),
        high=Decimal("64100.00"),
        low=Decimal("64000.00"),
        close=Decimal("64050.00"),
        volume=Decimal("1.0"),
        source=Source.SOURCE_BINANCE,
    )
    assert await loop.handle_bar(binance_bar2) is True
    # Still only 1 order on Binance (no naked SHORT allowed)
    assert await fake_redis.xlen("orders.requests.binance_testnet") == 1
