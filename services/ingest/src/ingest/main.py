"""FastAPI entrypoint, leader-lease handover, and HTTP health/admin routes for ingest."""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
import redis.asyncio as aioredis
import structlog
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from common.admin import (
    TokenBucketRateLimiter,
    assert_ops_token_configured,
    configure_fastapi_docs_kwargs,
    rate_limit_get,
)
from common.bus import create_redis_client
from common.conncheck import create_conncheck_router
from common.db import create_db_pool
from common.leader import LeaderLeaseSupervisor, resolve_lease_key
from common.log import configure_logging
from ingest.alpaca.ws import AlpacaCryptoWS
from ingest.binance.ws import BinanceTestnetWS
from ingest.bybit.ws import BybitTestnetSpotWS
from ingest.coingecko.poller import CoinGeckoPoller
from ingest.config import IngestSettings
from ingest.heartbeat import HeartbeatWriter
from ingest.models import CanonicalBar, CanonicalTick
from ingest.okx.ws import OKXDemoWS
from ingest.persist import SourceFlusher
from ingest.supervisor import LaneTelemetry, VenueBarSink, supervise
from ingest.symbols import coingecko_ids_for_symbols

logger = structlog.get_logger(__name__)

_WATERMARK_SQL = """
SELECT symbol, MAX(EXTRACT(EPOCH FROM ts) * 1000)::bigint AS max_ts_ms
FROM market_candles
WHERE source = $1 AND timeframe = '1Min'
GROUP BY symbol;
"""

_ADMIN_RATE_LIMITER = TokenBucketRateLimiter(60)


class IngestRuntime:
    """Mutable runtime container attached to `app.state.rt`."""

    def __init__(self, settings: IngestSettings) -> None:
        self.settings = settings
        self.pool_live: asyncpg.Pool | None = None
        self.pool_backfill: asyncpg.Pool | None = None
        self.redis: aioredis.Redis | None = None
        self.lease: LeaderLeaseSupervisor | None = None
        self.q_bars: dict[str, asyncio.Queue[CanonicalBar]] = {}
        self.q_ticks: dict[str, asyncio.Queue[CanonicalTick]] = {}
        self.flushers: dict[str, SourceFlusher] = {}
        self.telemetry: dict[str, LaneTelemetry] = {}
        self.coingecko: CoinGeckoPoller | None = None
        self.heartbeat: HeartbeatWriter | None = None

        for source, syms in settings.symbols_by_source().items():
            self.q_bars[source] = asyncio.Queue(maxsize=settings.bar_queue_size)
            self.q_ticks[source] = asyncio.Queue(maxsize=settings.tick_queue_size)
            self.telemetry[source] = LaneTelemetry(source=source, enabled=bool(syms))


async def load_source_watermarks(
    pool: object,
    source: str,
    telemetry: LaneTelemetry,
    *,
    symbols: list[str] | None = None,
    now_ms: int | None = None,
) -> dict[str, int]:
    """Load per-symbol 1Min watermarks for `source` from `market_candles`."""
    current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    default_wm = current_ms - 3_600_000
    rows = await pool.fetch(_WATERMARK_SQL, source)  # type: ignore[attr-defined]
    per_symbol: dict[str, int] = {}
    max_wm = -1
    for row in rows:
        sym = str(row["symbol"])
        raw_wm = row["max_ts_ms"]
        if raw_wm is not None:
            wm = int(raw_wm)
            per_symbol[sym] = wm
            max_wm = max(max_wm, wm)

    for sym in symbols or []:
        per_symbol.setdefault(sym, default_wm)

    telemetry.symbol_watermarks = per_symbol
    telemetry.persist_watermark_ts_ms = max_wm
    telemetry.publish_watermark_ts_ms = max_wm
    return per_symbol


def _bind_stop(
    coro_fn: Callable[[asyncio.Event], Awaitable[None]],
    stop_event: asyncio.Event,
) -> Callable[[], Awaitable[None]]:
    async def _call() -> None:
        await coro_fn(stop_event)

    return _call


def _build_venue_listener(
    source: str,
    settings: IngestSettings,
    sink: VenueBarSink,
    telemetry: LaneTelemetry,
) -> AlpacaCryptoWS | BinanceTestnetWS | BybitTestnetSpotWS | OKXDemoWS:
    if source == "ALPACA":
        return AlpacaCryptoWS(settings, sink, telemetry)
    if source == "BINANCE":
        return BinanceTestnetWS(settings, sink, telemetry)
    if source == "BYBIT":
        return BybitTestnetSpotWS(settings, sink, telemetry)
    if source == "OKX":
        return OKXDemoWS(settings, sink, telemetry)
    raise ValueError(f"Unsupported ingest source: {source!r}")


async def run_leader_session(
    rt: IngestRuntime,
    fencing_token: int,
    *,
    listener_override: dict[str, Callable[[asyncio.Event], Any]] | None = None,
) -> None:
    """Run handover watermarks, 4 isolated flushers, 4 listeners, CoinGecko, and heartbeats."""
    assert rt.pool_live is not None
    assert rt.pool_backfill is not None
    assert rt.redis is not None

    symbols_map = rt.settings.symbols_by_source()
    enabled_sources = [src for src, tel in rt.telemetry.items() if tel.enabled]

    logger.info(
        "ingest_leader_session_starting",
        fencing_token=fencing_token,
        enabled_sources=enabled_sources,
    )

    # 1. Load per-source watermarks in parallel using pool_backfill
    await asyncio.gather(
        *(
            load_source_watermarks(
                rt.pool_backfill,
                src,
                rt.telemetry[src],
                symbols=symbols_map[src],
            )
            for src in enabled_sources
        )
    )

    flusher_stop = asyncio.Event()
    worker_stop = asyncio.Event()
    flusher_tasks: list[asyncio.Task[None]] = []
    worker_tasks: list[asyncio.Task[None]] = []

    # 2. Spawn 4 independent per-source flushers (never a shared TaskGroup)
    for src in enabled_sources:
        flusher = SourceFlusher(
            source=src,
            settings=rt.settings,
            q_bars=rt.q_bars[src],
            pool_live=rt.pool_live,
            redis=rt.redis,
            telemetry=rt.telemetry[src],
        )
        rt.flushers[src] = flusher
        flusher_tasks.append(
            asyncio.create_task(
                supervise(f"flusher.{src}", _bind_stop(flusher.run, flusher_stop), flusher_stop),
                name=f"flusher.{src}",
            )
        )

    # 3. Spawn 4 isolated venue listeners (each supervised independently)
    for src in enabled_sources:
        tel = rt.telemetry[src]
        sink = VenueBarSink(
            source=src,
            q_bars=rt.q_bars[src],
            telemetry=tel,
            q_ticks=rt.q_ticks[src],
            ws_pause_budget_s=rt.settings.ws_pause_budget_s,
        )
        if listener_override and src in listener_override:
            fn = listener_override[src]
            worker_tasks.append(
                asyncio.create_task(
                    supervise(
                        f"listener.{src}",
                        _bind_stop(fn, worker_stop),
                        worker_stop,
                        telemetry=tel,
                    ),
                    name=f"listener.{src}",
                )
            )
        else:
            listener = _build_venue_listener(src, rt.settings, sink, tel)

            async def _gap_cb(
                sym: str,
                from_ms: int,
                to_ms: int,
                lst: Any = listener,
            ) -> None:
                await lst.backfill_range([sym], from_ms, to_ms)

            sink._gap_callback = _gap_cb
            worker_tasks.append(
                asyncio.create_task(
                    supervise(
                        f"listener.{src}",
                        _bind_stop(listener.run, worker_stop),
                        worker_stop,
                        telemetry=tel,
                    ),
                    name=f"listener.{src}",
                )
            )

    # 4. Spawn off-bus CoinGecko poller and heartbeat writer
    all_symbols = [sym for syms in symbols_map.values() for sym in syms]
    cg_ids = coingecko_ids_for_symbols(all_symbols)
    coingecko = CoinGeckoPoller(
        ids=cg_ids,
        period_s=rt.settings.coingecko_poll_seconds,
        api_base=rt.settings.coingecko_api_base,
        api_key=rt.settings.coingecko_api_key,
    )
    rt.coingecko = coingecko
    if coingecko.enabled():
        worker_tasks.append(
            asyncio.create_task(
                supervise("coingecko.poll", _bind_stop(coingecko.run, worker_stop), worker_stop),
                name="coingecko.poll",
            )
        )
    else:
        logger.info("coingecko_poller_skipped_no_key")

    heartbeat = HeartbeatWriter(
        settings=rt.settings,
        redis=rt.redis,
        pool=rt.pool_live,
        telemetry_by_source=rt.telemetry,
    )
    rt.heartbeat = heartbeat
    worker_tasks.append(
        asyncio.create_task(
            supervise("heartbeat.writer", _bind_stop(heartbeat.run, worker_stop), worker_stop),
            name="heartbeat.writer",
        )
    )

    try:
        await asyncio.Event().wait()
    finally:
        worker_stop.set()
        for task in worker_tasks:
            task.cancel()
        await asyncio.gather(*worker_tasks, return_exceptions=True)

        # Drain in-flight batches briefly (<= 2.0s) before stopping flushers
        flusher_stop.set()
        if flusher_tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*flusher_tasks, return_exceptions=True),
                    timeout=2.0,
                )
            except TimeoutError:
                for task in flusher_tasks:
                    task.cancel()
                await asyncio.gather(*flusher_tasks, return_exceptions=True)


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
    """Initialize Supavisor pools, Redis client, and `lease:ingest` leader supervisor."""
    settings = IngestSettings()
    settings.validate_boot()
    assert_ops_token_configured(settings.ops_control_token)
    configure_logging(settings.service_name, settings.log_level)

    rt = IngestRuntime(settings)
    fastapi_app.state.rt = rt

    rt.pool_live = await create_db_pool(
        settings.database_url,
        min_size=2,
        max_size=6,
        command_timeout=10.0,
        statement_cache_size=0,
    )
    rt.pool_backfill = await create_db_pool(
        settings.database_url,
        min_size=1,
        max_size=2,
        command_timeout=30.0,
        statement_cache_size=0,
    )
    rt.redis = create_redis_client(
        settings.redis_url,
        decode_responses=True,
        max_connections=10,
    )

    lease_key = resolve_lease_key(settings.service_name)
    rt.lease = LeaderLeaseSupervisor(
        rt.redis,
        lease_key,
        ttl_ms=settings.leader_lease_ttl_ms,
        worker_factory=lambda token: [run_leader_session(rt, token)],
    )
    await rt.lease.start()

    try:
        yield
    finally:
        if rt.lease is not None:
            await rt.lease.stop()
        if rt.redis is not None:
            await rt.redis.aclose()
        if rt.pool_backfill is not None:
            await rt.pool_backfill.close()
        if rt.pool_live is not None:
            await rt.pool_live.close()


def _resolve_expected_ops_token(request: Request) -> str:
    rt: IngestRuntime | None = getattr(request.app.state, "rt", None)
    if rt is not None and rt.settings.ops_control_token:
        return rt.settings.ops_control_token
    return os.environ.get("OPS_CONTROL_TOKEN", "")


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def require_admin_token(request: Request) -> str:
    """Validate `Authorization: Bearer <OPS_CONTROL_TOKEN>` in constant time."""
    expected = _resolve_expected_ops_token(request)
    auth_header = request.headers.get("authorization", "")
    parts = auth_header.split(" ", 1)
    provided = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    if not expected or not provided or not secrets.compare_digest(
        provided.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthorized",
        )
    if not _ADMIN_RATE_LIMITER.allow(_client_ip(request)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="rate_limit_exceeded",
        )
    return provided


app = FastAPI(
    title="BaturTrade Data Ingestion Service",
    lifespan=lifespan,
    **configure_fastapi_docs_kwargs(),
)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Unauthenticated fast liveness probe (passes before lease acquisition)."""
    return {"status": "ok"}


@app.get("/readyz", dependencies=[Depends(rate_limit_get)])
async def readyz(request: Request) -> JSONResponse:
    """Readiness probe checking Postgres, Redis, and `lease:ingest` leadership state."""
    rt: IngestRuntime | None = getattr(request.app.state, "rt", None)
    if rt is None or rt.pool_live is None or rt.redis is None or rt.lease is None:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "ready": False, "detail": "runtime_not_initialized"},
        )

    db_ok = False
    redis_ok = False
    detail = ""
    try:
        await rt.pool_live.fetchval("SELECT 1")
        db_ok = True
    except (asyncpg.PostgresError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        detail = str(exc)

    try:
        await rt.redis.ping()
        redis_ok = True
    except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        detail = detail or str(exc)

    ready = db_ok and redis_ok
    is_leader = bool(rt.lease.is_leader)
    payload: dict[str, Any] = {
        "status": "ready" if ready else "error",
        "ready": ready,
        "service": rt.settings.service_name,
        "state": "leader" if is_leader else "standby",
        "is_leader": is_leader,
        "leader": is_leader,
        "fencing_token": int(rt.lease.fencing_token),
        "db_ok": db_ok,
        "redis_ok": redis_ok,
    }
    if detail:
        payload["detail"] = detail

    return JSONResponse(
        status_code=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload,
    )


@app.get("/admin/lanes", dependencies=[Depends(require_admin_token)])
async def admin_lanes(request: Request) -> dict[str, Any]:
    """Return per-source lane health, queue depth, and watermark telemetry."""
    rt: IngestRuntime | None = getattr(request.app.state, "rt", None)
    if rt is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="runtime_not_initialized",
        )
    now_ms = int(time.time() * 1000)
    lanes: dict[str, Any] = {}
    for source, tel in rt.telemetry.items():
        flusher = rt.flushers.get(source)
        lanes[source] = {
            "enabled": tel.enabled,
            "connected": tel.connected,
            "paused": tel.paused,
            "last_bar_ts_ms": tel.last_bar_ts_ms,
            "last_bar_age_ms": tel.last_bar_age_ms(now_ms),
            "reconnect_count": tel.reconnect_count,
            "listener_restarts": tel.listener_restarts,
            "q_bars_depth": rt.q_bars[source].qsize(),
            "outbox_depth": flusher.outbox_depth if flusher else 0,
            "persist_watermark_ts_ms": tel.persist_watermark_ts_ms,
            "publish_watermark_ts_ms": tel.publish_watermark_ts_ms,
            "geo_blocks": tel.geo_blocks,
            "persist_retries": tel.persist_retries,
            "outbox_dropped": tel.outbox_dropped,
        }
    return {
        "service": rt.settings.service_name,
        "is_leader": bool(rt.lease and rt.lease.is_leader),
        "fencing_token": int(rt.lease.fencing_token) if rt.lease else 0,
        "timestamp_ms": now_ms,
        "lanes": lanes,
    }


app.include_router(create_conncheck_router(require_admin_token, allowed_venue=None))
