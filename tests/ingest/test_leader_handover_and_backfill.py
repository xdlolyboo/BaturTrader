"""Offline tests for leader handover, watermark load, and multi-venue REST backfill."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import fakeredis.aioredis
import httpx
import pytest
import respx
from httpx import ASGITransport

from common.leader import LeaderLease, LeaderLeaseSupervisor
from ingest.alpaca.rest import fetch_gap_bars as alpaca_fetch_gap
from ingest.bybit.rest import fetch_gap_bars as bybit_fetch_gap
from ingest.config import IngestSettings
from ingest.heartbeat import upsert_showcase_heartbeats, write_redis_heartbeats
from ingest.main import IngestRuntime, app, load_source_watermarks
from ingest.okx.rest import fetch_gap_bars as okx_fetch_gap
from ingest.supervisor import LaneTelemetry


class _FakeWatermarkPool:
    def __init__(self, rows_by_source: dict[str, list[dict]]) -> None:
        self._rows_by_source = rows_by_source
        self.executed: list[tuple[str, tuple]] = []

    async def fetch(self, _sql: str, source: str):
        return self._rows_by_source.get(source, [])

    async def fetchval(self, _sql: str):
        return 1

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))

    def acquire(self):
        pool = self

        class _Ctx:
            async def __aenter__(self):
                return pool

            async def __aexit__(self, *args):
                return False

        return _Ctx()


async def test_standby_replica_reports_standby_and_acquires_after_handover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/postgres")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    settings = IngestSettings(_env_file=None)

    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    old_leader = LeaderLease(redis, lease_key="lease:ingest", ttl_ms=5000, instance_id="old-1")
    assert await old_leader.acquire() is True

    rt = IngestRuntime(settings)
    rt.pool_live = _FakeWatermarkPool({})  # type: ignore[assignment]
    rt.pool_backfill = rt.pool_live
    rt.redis = redis

    worker_started = asyncio.Event()

    async def fake_worker(_token: int) -> None:
        worker_started.set()
        await asyncio.sleep(60)

    rt.lease = LeaderLeaseSupervisor(
        redis,
        "lease:ingest",
        ttl_ms=3000,
        worker_factory=lambda tok: [fake_worker(tok)],
    )
    app.state.rt = rt
    await rt.lease.start()
    await asyncio.sleep(0.05)

    # Standby replica must not run workers while old leader holds lease:ingest
    assert worker_started.is_set() is False
    assert rt.lease.is_leader is False

    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        h_resp = await client.get("/healthz")
        assert h_resp.status_code == 200
        assert h_resp.json() == {"status": "ok"}

        r_resp = await client.get("/readyz")
        assert r_resp.status_code == 200
        body = r_resp.json()
        assert body["state"] == "standby"
        assert body["is_leader"] is False

    # Graceful handover: old leader releases -> new replica acquires immediately on next loop
    await old_leader.release(handover=True)
    await asyncio.wait_for(worker_started.wait(), timeout=2.0)
    assert rt.lease.is_leader is True
    assert rt.lease.fencing_token >= 2

    await rt.lease.stop()
    await redis.aclose()


async def test_load_watermarks_and_rest_backfill_ordering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    pool = _FakeWatermarkPool(
        {
            "BYBIT": [{"symbol": "BTC/USDT", "max_ts_ms": 1772668800000}],
            "OKX": [{"symbol": "BTC/USDT", "max_ts_ms": 1772668800000}],
            "ALPACA": [{"symbol": "BTC/USD", "max_ts_ms": 1772668800000}],
        }
    )

    byb_tel = LaneTelemetry(source="BYBIT")
    okx_tel = LaneTelemetry(source="OKX")
    alp_tel = LaneTelemetry(source="ALPACA")
    await asyncio.gather(
        load_source_watermarks(pool, "BYBIT", byb_tel, symbols=["BTC/USDT", "ETH/USDT"]),
        load_source_watermarks(pool, "OKX", okx_tel, symbols=["BTC/USDT"]),
        load_source_watermarks(pool, "ALPACA", alp_tel, symbols=["BTC/USD"]),
    )
    assert byb_tel.persist_watermark_ts_ms == 1772668800000
    assert byb_tel.symbol_watermarks["BTC/USDT"] == 1772668800000
    assert byb_tel.symbol_watermarks["ETH/USDT"] > 0

    with respx.mock(assert_all_mocked=True) as router:
        # Bybit returns newest-first -> must reverse to ascending order and skip unclosed minute
        router.get("https://api-testnet.bybit.com/v5/market/kline").mock(
            return_value=httpx.Response(
                200,
                json={
                    "retCode": 0,
                    "result": {
                        "list": [
                            ["1772668980000", "103", "104", "102", "103", "1", "103"],  # unclosed
                            ["1772668920000", "102", "103", "101", "102", "2", "204"],
                            ["1772668860000", "101", "102", "100", "101", "3", "303"],
                        ]
                    },
                },
            )
        )
        # OKX returns newest-first -> must reverse to ascending order and filter confirm=="1"
        router.get("https://openapi.okx.com/api/v5/market/history-candles").mock(
            return_value=httpx.Response(
                200,
                json={
                    "code": "0",
                    "data": [
                        ["1772668980000", "103", "104", "102", "103", "1", "103", "103", "0"],
                        ["1772668920000", "102", "103", "101", "102", "2", "204", "204", "1"],
                        ["1772668860000", "101", "102", "100", "101", "3", "303", "303", "1"],
                    ],
                },
            )
        )
        # Alpaca paginated with next_page_token
        t1 = datetime.fromtimestamp(1772668860, tz=UTC).isoformat().replace("+00:00", "Z")
        t2 = datetime.fromtimestamp(1772668920, tz=UTC).isoformat().replace("+00:00", "Z")
        router.get("https://data.alpaca.markets/v1beta3/crypto/us/bars").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "bars": {
                            "BTC/USD": [
                                {"t": t1, "o": 101, "h": 102, "l": 100, "c": 101, "v": 2, "vw": 101}
                            ]
                        },
                        "next_page_token": "page-2",
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "bars": {
                            "BTC/USD": [
                                {"t": t2, "o": 102, "h": 103, "l": 101, "c": 102, "v": 3, "vw": 102}
                            ]
                        },
                        "next_page_token": None,
                    },
                ),
            ]
        )

        byb_bars = await bybit_fetch_gap(
            "https://api-testnet.bybit.com",
            ["BTC/USDT"],
            1772668800000,
            1772668980000,
        )
        okx_bars = await okx_fetch_gap(
            "https://openapi.okx.com",
            ["BTC/USDT"],
            1772668800000,
            1772668980000,
        )
        alp_bars = await alpaca_fetch_gap(
            "https://data.alpaca.markets/v1beta3/crypto/us",
            "key",
            "secret",
            ["BTC/USD"],
            1772668800000,
            1772668980000,
        )

    assert [b.timestamp_ms for b in byb_bars] == [1772668860000, 1772668920000]
    assert [b.timestamp_ms for b in okx_bars] == [1772668860000, 1772668920000]
    assert [b.timestamp_ms for b in alp_bars] == [1772668860000, 1772668920000]


async def test_heartbeat_writer_redis_and_showcase_upserts() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    pool = _FakeWatermarkPool({})
    tels = {
        "ALPACA": LaneTelemetry(source="ALPACA", enabled=True, connected=True, last_bar_ts_ms=1000),
        "BINANCE": LaneTelemetry(source="BINANCE", enabled=False, connected=False),
    }

    written = await write_redis_heartbeats(redis, tels, ttl_s=30, now_ms=6000)
    assert written == 1
    assert await redis.get("ops:ingest:heartbeat:ALPACA") == "6000"
    assert await redis.get("ops:ingest:last_bar_age_ms:ALPACA") == "5000"
    assert await redis.get("ops:ingest:heartbeat:BINANCE") is None

    upserted = await upsert_showcase_heartbeats(pool, tels, now_ms=6000)
    assert upserted == 1
    assert pool.executed[0][1] == ("ingest:ALPACA", "alpaca_paper", "online", True, 5000)
    await redis.aclose()
