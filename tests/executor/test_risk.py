"""Pre-trade risk evaluator chain, Locked Option A kill isolation, and supervisor tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import fakeredis.aioredis
import pytest
from conftest import (
    InMemoryExecutionWriter,
    InMemoryOrderStore,
    InMemoryPriceRepository,
    make_order_request,
    make_settings,
)

from common.leader import LeaderLease
from executor.adapters.fake import FakeBrokerAdapter
from executor.adapters.rules import AssetRules
from executor.bus_workers import EgressPublishers
from executor.domain import (
    OrderStatus,
    OrderType,
    Position,
    RiskParameters,
    RiskRejectedError,
    Side,
    TimeInForce,
    Venue,
)
from executor.oms import OMSEngine
from executor.risk import KillSwitchManager, PauseManager, PreTradeRiskEngine
from executor.supervisor import supervise_task


def _build_oms_stack(
    redis: fakeredis.aioredis.FakeRedis,
    venue: Venue,
    *,
    price_repo: InMemoryPriceRepository | None = None,
    adapter: FakeBrokerAdapter | None = None,
    max_notional: Decimal = Decimal(5000),
    daily_max_loss: Decimal = Decimal(500),
) -> tuple[OMSEngine, FakeBrokerAdapter, InMemoryPriceRepository, KillSwitchManager, PauseManager]:
    settings = make_settings(
        venue,
        EXECUTOR_MAX_NOTIONAL_USD=max_notional,
        EXECUTOR_DAILY_MAX_LOSS_USD=daily_max_loss,
    )
    pr = price_repo or InMemoryPriceRepository()
    ad = adapter or FakeBrokerAdapter(venue)
    store = InMemoryOrderStore(venue)
    exec_w = InMemoryExecutionWriter(venue, store)
    ks = KillSwitchManager(redis, venue=venue)
    pm = PauseManager(redis)
    egress = EgressPublishers(redis)
    lease = LeaderLease(redis, lease_key=f"lease:executor:{venue.value}", ttl_ms=5000)
    risk = PreTradeRiskEngine(
        settings=settings,
        venue=venue,
        adapter=ad,
        price_repo=pr,
        order_store=store,
        kill_switch=ks,
        pause_mgr=pm,
        notify_pub=egress.notifications,
    )
    oms = OMSEngine(
        venue=venue,
        adapter=ad,
        order_store=store,
        exec_writer=exec_w,
        risk_engine=risk,
        kill_switch=ks,
        pause_mgr=pm,
        lease=lease,
        report_pub=egress.reports,
        notify_pub=egress.notifications,
    )
    return oms, ad, pr, ks, pm


async def test_locked_option_a_venue_vs_global_kill_isolation(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """§5.1 Locked Option A: venue kill sets RISK_KILL_SWITCH without halting other 3 venues."""
    pr = InMemoryPriceRepository()
    pr.set_price("BTC/USDT", "BYBIT", Decimal(60000))
    pr.set_price("BTC/USDT", "OKX", Decimal(60000))

    oms_byb, _, _, ks_byb, _ = _build_oms_stack(fake_redis, Venue.BYBIT_TESTNET, price_repo=pr)
    oms_okx, _, _, _, _ = _build_oms_stack(fake_redis, Venue.OKX_DEMO, price_repo=pr)
    await oms_byb.lease.acquire()
    await oms_okx.lease.acquire()

    # Arm ONLY bybit_testnet
    await ks_byb.arm_venue(reason="test_venue_kill")
    assert await fake_redis.get("risk:kill_switch") is None
    assert await fake_redis.get("risk:kill_switch:bybit_testnet") == "1"

    # Bybit rejects with RISK_KILL_SWITCH
    with pytest.raises(RiskRejectedError) as exc_info:
        await oms_byb.handle_intent(
            make_order_request(venue=Venue.BYBIT_TESTNET, quantity=Decimal("0.01"))
        )
    assert exc_info.value.code == "RISK_KILL_SWITCH"

    # OKX continues accepting orders normally
    okx_state = await oms_okx.handle_intent(
        make_order_request(venue=Venue.OKX_DEMO, quantity=Decimal("0.01"), limit_price=Decimal(60000))
    )
    assert okx_state.status == OrderStatus.NEW


async def test_price_source_isolation_blocks_cross_venue_fallback(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Missing BINANCE 1Min candle fails closed even if ALPACA has a fresh candle."""
    pr = InMemoryPriceRepository()
    pr.set_price("BTC/USD", "ALPACA", Decimal(60000))
    pr.set_price("BTC/USDT", "ALPACA", Decimal(60000))

    oms_bin, _, _, _, _ = _build_oms_stack(fake_redis, Venue.BINANCE_TESTNET, price_repo=pr)
    await oms_bin.lease.acquire()

    with pytest.raises(RiskRejectedError) as exc_info:
        await oms_bin.handle_intent(
            make_order_request(
                venue=Venue.BINANCE_TESTNET,
                symbol="BTC/USDT",
                quantity=Decimal("0.01"),
                limit_price=Decimal(60000),
            )
        )
    assert exc_info.value.code == "RISK_FAT_FINGER"

    # Stale candle (> executor_price_max_age_ms) also fails closed
    pr.set_price(
        "BTC/USDT",
        "BINANCE",
        Decimal(60000),
        ts=datetime.now(UTC) - timedelta(seconds=120),
    )
    with pytest.raises(RiskRejectedError) as exc_info2:
        await oms_bin.handle_intent(
            make_order_request(
                venue=Venue.BINANCE_TESTNET,
                symbol="BTC/USDT",
                quantity=Decimal("0.01"),
                limit_price=Decimal(60000),
            )
        )
    assert exc_info2.value.code == "RISK_FAT_FINGER"


async def test_daily_loss_circuit_breaker_arms_venue_cancels_opens_no_flatten(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    pr = InMemoryPriceRepository()
    pr.set_price("BTC/USDT", "OKX", Decimal(60000))
    adapter = FakeBrokerAdapter(
        Venue.OKX_DEMO,
        cash=Decimal(10000),
        realized_pnl_today=Decimal(-501),
        positions=[
            Position(
                venue=Venue.OKX_DEMO,
                symbol="BTC/USDT",
                qty=Decimal("0.1"),
                avg_entry_price=Decimal(60000),
                market_price=Decimal(60000),
                market_value=Decimal(6000),
                unrealized_pnl=Decimal(0),
            )
        ],
    )
    oms, ad, _, _, _ = _build_oms_stack(
        fake_redis, Venue.OKX_DEMO, price_repo=pr, adapter=adapter, daily_max_loss=Decimal(500)
    )
    await oms.lease.acquire()

    with pytest.raises(RiskRejectedError) as exc_info:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.OKX_DEMO,
                symbol="BTC/USDT",
                quantity=Decimal("0.01"),
                limit_price=Decimal(60000),
            )
        )
    assert exc_info.value.code == "RISK_DAILY_LOSS"
    assert await fake_redis.get("risk:kill_switch:okx_demo") == "1"
    assert await fake_redis.get("risk:kill_switch") is None
    assert ad.cancel_all_calls == 1
    assert len(ad.submitted_requests) == 0  # NO flatten orders submitted


async def test_all_other_risk_evaluators(fake_redis: fakeredis.aioredis.FakeRedis) -> None:
    pr = InMemoryPriceRepository()
    pr.set_price("BTC/USD", "ALPACA", Decimal(60000))
    adapter = FakeBrokerAdapter(Venue.ALPACA_PAPER, cash=Decimal(1000))
    adapter.set_rules(
        AssetRules(
            symbol="BTC/USD",
            vendor_symbol="BTC/USD",
            tradable=True,
            fractionable=True,
            shortable=False,
            min_order_size=Decimal("0.001"),
            min_trade_increment=Decimal("0.001"),
            price_increment=Decimal("0.01"),
            min_notional=Decimal(10),
        )
    )
    oms, ad, _, ks, pm = _build_oms_stack(
        fake_redis, Venue.ALPACA_PAPER, price_repo=pr, adapter=adapter, max_notional=Decimal(500)
    )
    await oms.lease.acquire()

    # PAUSED
    await pm.set_paused(True)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(make_order_request(venue=Venue.ALPACA_PAPER, quantity=Decimal("0.005")))
    assert e.value.code == "RISK_PAUSED"
    await pm.set_paused(False)

    # BROKER_DOWN
    oms.risk_engine.broker_ready = False
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(make_order_request(venue=Venue.ALPACA_PAPER, quantity=Decimal("0.005")))
    assert e.value.code == "RISK_BROKER_DOWN"
    oms.risk_engine.broker_ready = True

    # VENUE_MISMATCH
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(make_order_request(venue=Venue.OKX_DEMO, symbol="BTC/USDT"))
    assert e.value.code == "RISK_VENUE_MISMATCH"

    # RISK_INVALID (quote currency mismatch)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(make_order_request(venue=Venue.ALPACA_PAPER, symbol="BTC/USDT"))
    assert e.value.code == "RISK_INVALID"

    # RISK_UNSUPPORTED (FOK on Alpaca)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                time_in_force=TimeInForce.FOK,
                quantity=Decimal("0.005"),
            )
        )
    assert e.value.code == "RISK_UNSUPPORTED"

    # RISK_LOT_SIZE (< min_order_size)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                quantity=Decimal("0.0001"),
                limit_price=Decimal(60000),
            )
        )
    assert e.value.code == "RISK_LOT_SIZE"

    # RISK_MAX_NOTIONAL
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                quantity=Decimal("0.02"),
                limit_price=Decimal(60000),
            )
        )
    assert e.value.code == "RISK_MAX_NOTIONAL"

    # RISK_FAT_FINGER (> 150 bps above 60000)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                quantity=Decimal("0.005"),
                limit_price=Decimal(62000),
            )
        )
    assert e.value.code == "RISK_FAT_FINGER"

    # RISK_NO_SHORT (SELL with 0 position)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                side=Side.SELL,
                quantity=Decimal("0.005"),
                limit_price=Decimal(60000),
            )
        )
    assert e.value.code == "RISK_NO_SHORT"

    # RISK_BUYING_POWER
    ad.buying_power = Decimal(100)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                side=Side.BUY,
                quantity=Decimal("0.005"),
                limit_price=Decimal(60000),
            )
        )
    assert e.value.code == "RISK_BUYING_POWER"
    ad.buying_power = Decimal(1000)

    # RISK_OVERRIDE (per-order max_deviation_bps=10 tightened below 150 bps)
    with pytest.raises(RiskRejectedError) as e:
        await oms.handle_intent(
            make_order_request(
                venue=Venue.ALPACA_PAPER,
                symbol="BTC/USD",
                side=Side.BUY,
                order_type=OrderType.LIMIT,
                quantity=Decimal("0.005"),
                limit_price=Decimal(60500),
                risk=RiskParameters(max_deviation_bps=10),
            )
        )
    assert e.value.code == "RISK_OVERRIDE"
    assert not await ks.is_armed()


async def test_supervise_task_fail_closes_venue_after_five_failures(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    ks = KillSwitchManager(fake_redis, venue=Venue.OKX_DEMO)
    adapter = FakeBrokerAdapter(Venue.OKX_DEMO)
    egress = EgressPublishers(fake_redis)

    async def always_fail() -> None:
        raise RuntimeError("boom")

    await supervise_task(
        "test_worker",
        always_fail,
        venue=Venue.OKX_DEMO,
        kill_switch=ks,
        adapter=adapter,
        notify_pub=egress.notifications,
        critical=True,
        max_failures=5,
        window_sec=60.0,
        initial_backoff_s=0.001,
        max_backoff_s=0.002,
    )
    assert await fake_redis.get("risk:kill_switch:okx_demo") == "1"
    assert await fake_redis.get("risk:kill_switch") is None
    assert adapter.cancel_all_calls == 1


async def test_price_repository_measures_1min_staleness_from_bar_close() -> None:
    """1Min candles store OPEN ts (`now - 65s` closed 5s ago) and must not falsely fail PRICE_STALE."""
    from executor.persist import PriceRepository

    class _StubPool:
        def __init__(self, row: dict[str, object]) -> None:
            self._row = row

        async def fetchrow(self, _query: str, *_args: object) -> dict[str, object]:
            return self._row

    # Freshly closed 1Min candle (opened 65s ago -> closed 5s ago) passes even 15s threshold
    fresh_open_ts = datetime.now(UTC) - timedelta(seconds=65)
    repo_fresh = PriceRepository(_StubPool({"close": Decimal(62000), "ts": fresh_open_ts}))  # type: ignore[arg-type]
    px, _ = await repo_fresh.get_last_price("BTC/USDT", "OKX", max_age_ms=15000)
    assert px == Decimal(62000)

    # Genuinely stale 1Min candle (opened 200s ago -> closed 140s ago) fails closed against 90s cap
    stale_open_ts = datetime.now(UTC) - timedelta(seconds=200)
    repo_stale = PriceRepository(_StubPool({"close": Decimal(62000), "ts": stale_open_ts}))  # type: ignore[arg-type]
    with pytest.raises(RiskRejectedError) as exc_info:
        await repo_stale.get_last_price("BTC/USDT", "OKX", max_age_ms=90000)
    assert exc_info.value.code == "RISK_FAT_FINGER"
    assert "PRICE_STALE" in exc_info.value.detail
