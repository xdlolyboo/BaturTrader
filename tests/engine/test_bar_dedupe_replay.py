"""Tests for dual BarDeduplicator (10k LRU + Redis SET NX EX 86400) on bar replay."""

from __future__ import annotations

from decimal import Decimal

import pytest

from common.contracts import MarketDataEvent, Source
from engine.bus.dedupe import BarDeduplicator
from engine.domain.enums import VenueId
from engine.strategies.symbolic_stub import SymbolicReferenceStrategy


@pytest.mark.asyncio
async def test_duplicate_event_id_bar_replay_public_stub(engine_loop, fake_redis) -> None:
    """Verifies BarDeduplicator prevents duplicate event_id from stepping strategies twice
    (both in-process LRU hit and simulated leader handover via Redis SET NX).
    """
    wire_bar = MarketDataEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-111111111111",
        symbol="BTC/USDT",
        timestamp_ms=1_772_668_800_000,
        timeframe="1Min",
        open=Decimal("64000.00"),
        high=Decimal("64100.00"),
        low=Decimal("63950.00"),
        close=Decimal("64050.00"),
        volume=Decimal("1.25"),
        vwap=Decimal("64020.00"),
        source=Source.SOURCE_OKX,
    )

    assert await engine_loop.handle_bar(wire_bar) is True
    okx_lane = engine_loop.lanes[VenueId.OKX_DEMO]
    stub = okx_lane.strategies[0]
    if isinstance(stub, SymbolicReferenceStrategy):
        assert stub._bars_seen["BTC/USDT"] == 1

    # Replay same event_id -> LRU hit, does not step strategy again
    replayed = wire_bar.model_copy(update={"close": Decimal("99999.00")})
    assert await engine_loop.handle_bar(replayed) is True
    if isinstance(stub, SymbolicReferenceStrategy):
        assert stub._bars_seen["BTC/USDT"] == 1

    # Simulated leader handover: fresh BarDeduplicator with empty local LRU still sees Redis key
    handover_dedupe = BarDeduplicator(fake_redis)
    assert await handover_dedupe.is_duplicate_or_mark(wire_bar.event_id) is True
    assert await fake_redis.ttl(f"engine:dedupe:bar:{wire_bar.event_id}") > 0


@pytest.mark.asyncio
async def test_duplicate_event_id_bar_replay_no_double_step(engine_settings, fake_redis, fake_db_pool) -> None:
    """Private O(1) strategy replay test (skipped cleanly when strategies/private/ is absent)."""
    pytest.importorskip("engine.strategies.private.registry")
    from common.leader import LeaderElector
    from engine.loop.engine import EngineLoop
    from engine.strategies.private.ema_crossover import EmaCrossoverStrategy

    private_settings = engine_settings.model_copy(
        update={"engine_strategy_module": "engine.strategies.private.registry:build_strategy_set"}
    )
    leader = LeaderElector(fake_redis, key="lease:engine", ttl_ms=15_000, instance_id="priv-1")
    await leader.acquire()
    loop = EngineLoop(
        settings=private_settings,
        redis_client=fake_redis,
        db_pool=fake_db_pool,  # type: ignore[arg-type]
        leader=leader,
    )

    wire_bar = MarketDataEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-111111111112",
        symbol="BTC/USDT",
        timestamp_ms=1_772_668_800_000,
        timeframe="1Min",
        open=Decimal("64000.00"),
        high=Decimal("64100.00"),
        low=Decimal("63950.00"),
        close=Decimal("64050.00"),
        volume=Decimal("1.25"),
        vwap=Decimal("64020.00"),
        source=Source.SOURCE_OKX,
    )

    assert await loop.handle_bar(wire_bar) is True
    okx_lane = loop.lanes["okx_demo"]  # type: ignore[index]
    ema_strat = okx_lane.strategies[0]
    assert isinstance(ema_strat, EmaCrossoverStrategy)
    first_fast_ema = ema_strat._states["BTC/USDT"].fast_ema
    assert ema_strat._states["BTC/USDT"].bars_seen == 1

    replayed_bar = wire_bar.model_copy(update={"close": Decimal("99999.00")})
    assert await loop.handle_bar(replayed_bar) is True
    assert ema_strat._states["BTC/USDT"].bars_seen == 1
    assert ema_strat._states["BTC/USDT"].fast_ema == first_fast_ema


@pytest.mark.asyncio
async def test_engine_warmup_lanes_from_db_and_historical_bar_guard(
    engine_settings, fake_redis, fake_db_pool
) -> None:
    """Engine warms indicators from Postgres on startup and skips live orders on historical backfill bars."""
    from datetime import UTC, datetime, timedelta

    from common.leader import LeaderElector
    from engine.loop.engine import EngineLoop

    now = datetime.now(UTC).replace(second=0, microsecond=0)
    # 25 contiguous 1Min bars returned DESC (as SQL ORDER BY ts DESC returns)
    def _mock_candles(source: str, symbol: str, _tf: str, _limit: int) -> list[dict[str, object]]:
        if source != "OKX" or symbol != "BTC/USDT":
            return []
        rows: list[dict[str, object]] = []
        for i in range(25):
            bar_ts = now - timedelta(minutes=25 - i)
            px = Decimal(60000) + Decimal(i * 10)
            rows.append(
                {
                    "ts": bar_ts,
                    "symbol": symbol,
                    "timeframe": "1Min",
                    "open": px,
                    "high": px + Decimal(5),
                    "low": px - Decimal(5),
                    "close": px,
                    "volume": Decimal("1.5"),
                    "vwap": px,
                    "exchange": "okx",
                    "source": source,
                    "event_id": f"00000000-0000-0000-0000-0000000000{i:02d}",
                }
            )
        rows.reverse()
        return rows

    fake_db_pool.fetch_responses["FROM market_candles"] = _mock_candles
    guarded_settings = engine_settings.model_copy(
        update={"engine_max_live_bar_age_ms": 180_000}
    )
    leader = LeaderElector(fake_redis, key="lease:engine", ttl_ms=15_000, instance_id="warmup-1")
    await leader.acquire()
    loop = EngineLoop(
        settings=guarded_settings,
        redis_client=fake_redis,
        db_pool=fake_db_pool,  # type: ignore[arg-type]
        leader=leader,
    )

    loaded = await loop.warmup_lanes_from_db(max_bars=60)
    assert loaded == 25
    assert loop.lanes[VenueId.OKX_DEMO].buffer.count(VenueId.OKX_DEMO, "BTC/USDT") == 25

    # Backfilled bar from 1 hour ago warms buffer/strategy without emitting signals/orders
    old_ts_ms = int((now - timedelta(minutes=60)).timestamp() * 1000)
    old_bar = MarketDataEvent(
        event_id="3b9d72b0-5d0a-5e1c-8c1a-222222222222",
        symbol="ETH/USDT",
        timestamp_ms=old_ts_ms,
        timeframe="1Min",
        open=Decimal("3000.00"),
        high=Decimal("3010.00"),
        low=Decimal("2990.00"),
        close=Decimal("3005.00"),
        volume=Decimal("10.0"),
        vwap=Decimal("3002.00"),
        source=Source.SOURCE_OKX,
    )
    assert await loop.handle_bar(old_bar) is True
    assert loop.metrics["bars_warmup_only"] == 1
    assert loop.lanes[VenueId.OKX_DEMO].buffer.count(VenueId.OKX_DEMO, "ETH/USDT") == 1
