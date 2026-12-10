"""Tests for Decimal `PortfolioView` (notional buys, DB restore) and `PositionSizer`."""

from __future__ import annotations

from decimal import Decimal

import pytest
from common.contracts import (
    ExecutionReportEvent,
    MarketDataEvent,
    OrderRequestEvent,
    OrderStatus,
    RiskParameters,
    Side,
    Source,
)
from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection, VenueId
from engine.domain.signal import SignalEvent
from engine.risk.sizer import PositionSizer
from engine.state.portfolio_view import PortfolioView

from tests.engine.conftest import FakeDbPool


def _make_bar(venue_source: Source, symbol: str, close: str) -> CanonicalBar:
    wire = MarketDataEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-333333333333",
        symbol=symbol,
        timestamp_ms=1_772_668_800_000,
        timeframe="1Min",
        open=Decimal(close),
        high=Decimal(close),
        low=Decimal(close),
        close=Decimal(close),
        volume=Decimal("1.0"),
        source=venue_source,
    )
    bar = CanonicalBar.from_wire(wire)
    assert bar is not None
    return bar


@pytest.mark.asyncio
async def test_portfolio_view_notional_buy_and_restore() -> None:
    portfolio = PortfolioView(venue=VenueId.OKX_DEMO, buying_power_cap=Decimal("120.00"))
    sizer = PositionSizer(
        base_notional=Decimal("100.00"),
        max_notional=Decimal("200.00"),
        min_notional=Decimal("10.00"),
    )
    bar = _make_bar(Source.SOURCE_OKX, "BTC/USDT", "20000.00")

    long_sig = SignalEvent(
        signal_id="3b9d72b0-5d0a-5e1c-8c1a-444444444444",
        strategy_name="test_strat",
        symbol="BTC/USDT",
        venue=VenueId.OKX_DEMO.value,
        source="OKX",
        direction=SignalDirection.LONG,
        confidence=0.80,
        bar_timestamp=bar.timestamp,
        bar_event_id=bar.event_id,
        metadata={"size_scale": "1.0"},
    )

    # 100.00 * 0.80 * 1.0 = 80.00 (< buying_power_cap 120.00)
    assert sizer.target_notional(long_sig, portfolio, bar) == Decimal("80.00")
    sized = sizer.size(long_sig, portfolio, bar)
    assert sized is not None
    assert sized.metadata["target_notional"] == "80.00"

    # Register notional-only market BUY (quantity=None, ordered_qty=0)
    cid = "00000000-0000-5000-8000-000000000010"
    order = OrderRequestEvent(
        event_id=cid,
        client_order_id=cid,
        signal_id=long_sig.signal_id,
        symbol="BTC/USDT",
        action=Side.BUY,
        order_type="MARKET",  # type: ignore[arg-type]
        quantity=None,
        notional=Decimal("80.00"),
        time_in_force="GTC",  # type: ignore[arg-type]
        timestamp_ms=bar.timestamp,
        risk_parameters=RiskParameters(max_notional=Decimal("80.00"), max_deviation_bps=50),
        venue=VenueId.OKX_DEMO.value,  # type: ignore[arg-type]
    )
    portfolio.register_outbound_intent(order)
    assert portfolio.has_pending_buy("BTC/USDT") is True
    assert sizer.target_notional(long_sig, portfolio, bar) == Decimal("0.00")

    # Partial then full fill on notional-only market buy
    partial = ExecutionReportEvent(
        event_id="11111111-1111-5111-8111-111111111111",
        client_order_id=cid,
        exec_id="exec-1",
        symbol="BTC/USDT",
        status=OrderStatus.PARTIALLY_FILLED,
        filled_qty=Decimal("0.0020"),
        remaining_qty=Decimal(0),
        last_fill_qty=Decimal("0.0020"),
        last_fill_price=Decimal("20000.00"),
        timestamp_ms=bar.timestamp + 1000,
        venue=VenueId.OKX_DEMO.value,  # type: ignore[arg-type]
    )
    portfolio.apply_report(partial)
    assert portfolio.long_qty("BTC/USDT") == Decimal("0.0020")
    assert portfolio.has_pending_buy("BTC/USDT") is True

    # Duplicate exec_id ignored
    portfolio.apply_report(partial)
    assert portfolio.long_qty("BTC/USDT") == Decimal("0.0020")

    filled = ExecutionReportEvent(
        event_id="11111111-1111-5111-8111-111111111112",
        client_order_id=cid,
        exec_id="exec-2",
        symbol="BTC/USDT",
        status=OrderStatus.FILLED,
        filled_qty=Decimal("0.0025"),
        remaining_qty=Decimal(0),
        last_fill_qty=Decimal("0.0005"),
        last_fill_price=Decimal("20000.00"),
        timestamp_ms=bar.timestamp + 2000,
        venue=VenueId.OKX_DEMO.value,  # type: ignore[arg-type]
    )
    portfolio.apply_report(filled)
    assert portfolio.long_qty("BTC/USDT") == Decimal("0.0025")
    assert portfolio.has_long("BTC/USDT") is True
    assert portfolio.has_pending_buy("BTC/USDT") is False

    # Short signal sizes against held long mark notional: 0.0025 * 20000 = 50.00
    short_sig = long_sig.model_copy(update={"direction": SignalDirection.SHORT})
    assert sizer.target_notional(short_sig, portfolio, bar) == Decimal("50.00")

    # DB restore warms buying_power_cap, net positions, and open pending locks for that venue
    db_pool = FakeDbPool()
    db_pool.fetchrow_responses["FROM portfolio_snapshots"] = {
        "buying_power": Decimal("500.00"),
        "cash": Decimal("500.00"),
    }
    db_pool.fetch_responses["JOIN executions"] = [
        {"symbol": "ETH/USDT", "net_qty": Decimal("0.50"), "avg_buy_price": Decimal("2500.00")}
    ]
    db_pool.fetch_responses["AND status IN"] = [
        {
            "client_order_id": "00000000-0000-5000-8000-000000000099",
            "symbol": "BTC/USDT",
            "side": "BUY",
            "qty": None,
            "status": "NEW",
        }
    ]
    await portfolio.restore_from_db(db_pool, VenueId.OKX_DEMO.value)  # type: ignore[arg-type]
    assert portfolio.buying_power_cap == Decimal("500.00")
    assert portfolio.long_qty("ETH/USDT") == Decimal("0.50")
    assert portfolio.has_pending_buy("BTC/USDT") is True

    # Cross-venue report or order registration must raise
    with pytest.raises(ValueError):
        portfolio.apply_report(
            filled.model_copy(update={"venue": VenueId.BINANCE_TESTNET.value})
        )
    with pytest.raises(ValueError):
        await portfolio.restore_from_db(db_pool, VenueId.ALPACA_PAPER.value)  # type: ignore[arg-type]
