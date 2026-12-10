"""Tests for mid-bar leader lease loss guard and FastAPI HTTP endpoints."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from common.contracts import MarketDataEvent, Source
from common.leader import LeaderElector
from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection, VenueId
from engine.domain.sentiment import SentimentScore
from engine.domain.signal import SignalEvent
from engine.loop.engine import EngineLoop
from engine.main import app
from engine.strategies.base import BaseStrategy


class _LeaseDroppingStrategy(BaseStrategy):
    """Emits a LONG signal and flips `leader.is_leader = False` mid-bar."""

    name = "lease_drop_test"
    warmup_bars = 1

    def __init__(self, leader: LeaderElector) -> None:
        self._leader = leader

    def on_bar(self, bar: CanonicalBar) -> SignalEvent | None:
        self._leader.is_leader = False
        return SignalEvent(
            signal_id="pending",
            strategy_name=self.name,
            symbol=bar.symbol,
            venue="pending",
            source=bar.source,
            direction=SignalDirection.LONG,
            confidence=0.90,
            bar_timestamp=bar.timestamp,
            bar_event_id=bar.event_id,
        )

    def on_sentiment(self, sentiment: SentimentScore) -> None:
        return None


@pytest.mark.asyncio
async def test_mid_bar_lease_loss_aborts_publish(
    engine_settings,
    fake_redis,
    fake_db_pool,
) -> None:
    leader = LeaderElector(fake_redis, key="lease:engine", ttl_ms=15_000, instance_id="mid-1")
    await leader.acquire()
    loop = EngineLoop(
        settings=engine_settings,
        redis_client=fake_redis,
        db_pool=fake_db_pool,  # type: ignore[arg-type]
        leader=leader,
    )
    loop.lanes[VenueId.OKX_DEMO].strategies = [_LeaseDroppingStrategy(leader)]

    wire_bar = MarketDataEvent(
        event_id="44444444-4444-5444-8444-000000000001",
        symbol="BTC/USDT",
        timestamp_ms=1_772_668_800_000,
        timeframe="1Min",
        open=Decimal("64000.00"),
        high=Decimal("64100.00"),
        low=Decimal("63950.00"),
        close=Decimal("64050.00"),
        volume=Decimal("1.0"),
        source=Source.SOURCE_OKX,
    )

    should_ack = await loop.handle_bar(wire_bar)
    assert should_ack is False
    assert await fake_redis.xlen("orders.requests.okx_demo") == 0
    assert await fake_redis.xlen("signals.trade") == 0
    assert fake_db_pool.executed == []


@pytest.mark.asyncio
async def test_fastapi_health_ready_and_admin_lanes_auth(
    monkeypatch,
    engine_loop,
    engine_settings,
    fake_redis,
    fake_db_pool,
) -> None:
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "test-ops-token")
    monkeypatch.setenv("TRADING_MODE", "paper")

    from engine.config import get_settings

    get_settings.cache_clear()
    app.state.settings = engine_settings
    app.state.redis = fake_redis
    app.state.db_pool = fake_db_pool
    app.state.leader = engine_loop.leader
    app.state.engine_loop = engine_loop

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_health = await client.get("/healthz")
        assert r_health.status_code == 200
        assert r_health.json() == {"status": "ok"}

        r_ready = await client.get("/readyz")
        assert r_ready.status_code == 200
        assert r_ready.json()["ready"] is True
        assert r_ready.json()["is_leader"] is True

        r_unauth = await client.get("/admin/lanes")
        assert r_unauth.status_code == 401

        r_bad = await client.get("/admin/lanes", headers={"Authorization": "Bearer wrong"})
        assert r_bad.status_code == 403

        r_ok = await client.get("/admin/lanes", headers={"Authorization": "Bearer test-ops-token"})
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["service"] == "engine"
        assert set(body["lanes"].keys()) == {
            "alpaca_paper",
            "binance_testnet",
            "bybit_testnet",
            "okx_demo",
        }

    get_settings.cache_clear()
