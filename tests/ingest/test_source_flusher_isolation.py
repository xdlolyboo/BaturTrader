"""Offline tests for per-source SourceFlusher isolation, Supavisor retries, and supervisor isolation."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from decimal import Decimal

import asyncpg
import fakeredis.aioredis
import pytest

from common.contracts import Source
from ingest.config import IngestSettings
from ingest.models import CanonicalBar, bar_event_id
from ingest.persist import SourceFlusher
from ingest.supervisor import LaneTelemetry, supervise


def _make_bar(source_name: str, symbol: str, ts_ms: int) -> CanonicalBar:
    src = Source.coerce(source_name, "SOURCE_")
    return CanonicalBar(
        event_id=bar_event_id(symbol, "1Min", ts_ms, source_name),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal("100.0"),
        high=Decimal("105.0"),
        low=Decimal("99.0"),
        close=Decimal("102.0"),
        volume=Decimal("5.0"),
        vwap=Decimal("101.5"),
        exchange=source_name.lower(),
        source=src,
    )


class _FakeConn:
    def __init__(self, handler) -> None:
        self._handler = handler

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, sql: str, *args):
        return await self._handler(sql, *args)


class _FakePool:
    def __init__(self, handler) -> None:
        self._handler = handler

    @asynccontextmanager
    async def acquire(self):
        yield _FakeConn(self._handler)


async def test_source_flusher_isolation_and_supavisor_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@pooler.supabase.com:6543/postgres")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    settings = IngestSettings(_env_file=None, flush_ms=20, flush_size=50)

    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    persisted: dict[str, list[tuple[str, int]]] = {
        "ALPACA": [],
        "BINANCE": [],
        "BYBIT": [],
        "OKX": [],
    }
    binance_attempts = 0
    fast_done_times: dict[str, float] = {}
    t_start = time.monotonic()

    async def handle_fetchrow(_sql: str, *args):
        nonlocal binance_attempts
        ts_dt, symbol, _tf, *_rest, source_wire, _event_id = args
        ts_ms = int(ts_dt.timestamp() * 1000)

        if source_wire == "BINANCE":
            binance_attempts += 1
            if binance_attempts == 1:
                await asyncio.sleep(0.35)
                raise asyncpg.PostgresConnectionError("Supavisor transient pooler reset")

        persisted[source_wire].append((symbol, ts_ms))
        if source_wire != "BINANCE" and source_wire not in fast_done_times:
            fast_done_times[source_wire] = time.monotonic() - t_start
        return {"inserted": True}

    pool = _FakePool(handle_fetchrow)
    stop = asyncio.Event()
    queues: dict[str, asyncio.Queue[CanonicalBar]] = {}
    tels: dict[str, LaneTelemetry] = {}
    flushers: dict[str, SourceFlusher] = {}
    tasks: list[asyncio.Task[None]] = []

    symbols = {
        "ALPACA": "BTC/USD",
        "BINANCE": "BTC/USDT",
        "BYBIT": "BTC/USDT",
        "OKX": "BTC/USDT",
    }
    for src, sym in symbols.items():
        queues[src] = asyncio.Queue(maxsize=100)
        tels[src] = LaneTelemetry(source=src)
        flusher = SourceFlusher(
            src,
            settings,
            queues[src],
            pool,
            redis,
            tels[src],
            retry_schedule_s=(0.02, 0.05),
        )
        flushers[src] = flusher
        queues[src].put_nowait(_make_bar(src, sym, 1772668800000))
        tasks.append(asyncio.create_task(flusher.run(stop)))

    # Wait for non-Binance flushers first: they must finish well before Binance's 0.35s block
    deadline = time.monotonic() + 2.0
    while len(fast_done_times) < 3 and time.monotonic() < deadline:
        await asyncio.sleep(0.01)

    assert set(fast_done_times.keys()) == {"ALPACA", "BYBIT", "OKX"}
    assert all(elapsed < 0.25 for elapsed in fast_done_times.values())

    # Now wait for Binance retry to succeed and all 4 entries to hit market.bars
    while len(persisted["BINANCE"]) < 1 and time.monotonic() < time.monotonic() + 3.0:
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.05)

    entries = await redis.xrange("market.bars")
    for src in symbols:
        assert len(persisted[src]) == 1
        assert queues[src].qsize() == 0
    assert len(entries) == 4
    assert binance_attempts == 2
    assert tels["BINANCE"].persist_retries == 1

    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    await redis.aclose()


async def test_flusher_skips_xadd_on_conflict_update(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/postgres")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    settings = IngestSettings(_env_file=None, flush_ms=10, flush_size=10)
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def handle_conflict(_sql: str, *args):
        return {"inserted": False}

    q: asyncio.Queue[CanonicalBar] = asyncio.Queue(maxsize=10)
    tel = LaneTelemetry(source="OKX")
    flusher = SourceFlusher("OKX", settings, q, _FakePool(handle_conflict), redis, tel)
    q.put_nowait(_make_bar("OKX", "BTC/USDT", 1772668800000))

    inserted = await flusher.flush_once()
    assert inserted == 0
    assert flusher.outbox_depth == 0
    assert await redis.xrange("market.bars") == []
    await redis.aclose()


async def test_supervise_isolates_listener_crash() -> None:
    stop = asyncio.Event()
    tels = {
        src: LaneTelemetry(source=src, connected=True)
        for src in ("ALPACA", "BINANCE", "BYBIT", "OKX")
    }
    binance_runs = 0
    alpaca_ticks = 0

    async def run_binance() -> None:
        nonlocal binance_runs
        binance_runs += 1
        if binance_runs == 1:
            raise RuntimeError("boom in binance listener")
        tels["BINANCE"].connected = True
        await stop.wait()

    async def run_healthy(src: str) -> None:
        nonlocal alpaca_ticks
        tels[src].connected = True
        while not stop.is_set():
            if src == "ALPACA":
                alpaca_ticks += 1
            await asyncio.sleep(0.01)

    tasks = [
        asyncio.create_task(
            supervise(
                "listener.BINANCE",
                run_binance,
                stop,
                telemetry=tels["BINANCE"],
                base_delay=0.02,
            )
        ),
        asyncio.create_task(
            supervise("listener.ALPACA", lambda: run_healthy("ALPACA"), stop, telemetry=tels["ALPACA"])
        ),
        asyncio.create_task(
            supervise("listener.BYBIT", lambda: run_healthy("BYBIT"), stop, telemetry=tels["BYBIT"])
        ),
        asyncio.create_task(
            supervise("listener.OKX", lambda: run_healthy("OKX"), stop, telemetry=tels["OKX"])
        ),
    ]

    await asyncio.sleep(0.12)
    assert tels["BINANCE"].listener_restarts == 1
    assert binance_runs >= 2
    assert tels["ALPACA"].listener_restarts == 0
    assert tels["BYBIT"].listener_restarts == 0
    assert tels["OKX"].listener_restarts == 0
    assert tels["ALPACA"].connected is True
    assert alpaca_ticks >= 3

    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
