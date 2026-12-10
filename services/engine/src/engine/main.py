"""FastAPI entrypoint, lifespan supervisor, and ops endpoints for `services/engine`."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

import asyncpg
import structlog
from common.admin import assert_ops_token_configured, configure_fastapi_docs_kwargs
from common.bus import create_redis_client
from common.db import create_db_pool
from common.leader import LeaderElector, resolve_lease_key
from common.log import configure_logging
from common.paper_gate import assert_paper_trading_mode
from fastapi import Depends, FastAPI, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError

from engine.config import EngineSettings, get_settings
from engine.loop.engine import EngineLoop
from engine.loop.routing import ORDERED_VENUES

log = structlog.get_logger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)


async def supervise_task(
    name: str,
    coro_factory: Callable[[asyncio.Event], Awaitable[None]],
    stop_event: asyncio.Event,
) -> None:
    """Supervise a background loop with exponential backoff on unexpected crashes."""
    backoff = 1.0
    while not stop_event.is_set():
        try:
            await coro_factory(stop_event)
            break
        except asyncio.CancelledError:
            raise
        except (
            RedisError,
            asyncpg.PostgresError,
            OSError,
            TimeoutError,
            RuntimeError,
            ValueError,
        ) as exc:
            log.error("supervised_task_crashed", task=name, error=str(exc), retry_in_sec=backoff)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
            except TimeoutError:
                backoff = min(backoff * 2.0, 15.0)


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
    """Manage Redis/Postgres pools, `lease:engine` leadership, and EngineLoop tasks."""
    settings: EngineSettings = get_settings()
    assert_paper_trading_mode(settings.trading_mode)
    assert_ops_token_configured(settings.ops_control_token.get_secret_value())
    configure_logging(settings.service_name, settings.log_level)

    redis_client = create_redis_client(settings.redis_url, decode_responses=True)
    db_pool = await create_db_pool(
        settings.database_url,
        min_size=1,
        max_size=5,
        statement_cache_size=0,
    )

    leader = LeaderElector(
        redis=redis_client,
        key=resolve_lease_key(settings.service_name),
        ttl_ms=settings.leader_lease_ttl_ms,
    )
    engine_loop = EngineLoop(
        settings=settings,
        redis_client=redis_client,
        db_pool=db_pool,
        leader=leader,
    )
    await engine_loop.ensure_consumer_groups()
    leader.on_acquire(engine_loop.restore_all_lanes_from_db)

    stop_event = asyncio.Event()
    tasks = [
        asyncio.create_task(
            supervise_task("leader_lease", leader.run, stop_event),
            name="leader_lease",
        ),
        asyncio.create_task(
            supervise_task("kill_keys_poller", engine_loop.ctrl.poll_kill_keys_loop, stop_event),
            name="kill_keys_poller",
        ),
        asyncio.create_task(
            supervise_task("cg_decision_consumer", engine_loop.run_consumers, stop_event),
            name="cg_decision_consumer",
        ),
        asyncio.create_task(
            supervise_task("ops_heartbeat", engine_loop.heartbeat.run, stop_event),
            name="ops_heartbeat",
        ),
    ]

    fastapi_app.state.settings = settings
    fastapi_app.state.redis = redis_client
    fastapi_app.state.db_pool = db_pool
    fastapi_app.state.leader = leader
    fastapi_app.state.engine_loop = engine_loop

    try:
        yield
    finally:
        stop_event.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await leader.release()
        await db_pool.close()
        await redis_client.aclose()


app = FastAPI(
    title="BaturTrade Decision Engine",
    version="0.2.0",
    lifespan=lifespan,
    **configure_fastapi_docs_kwargs(),
)


def require_ops_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)],
    settings: Annotated[EngineSettings, Depends(get_settings)],
) -> None:
    """Validate `Authorization: Bearer <OPS_CONTROL_TOKEN>` in constant time."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    expected = settings.ops_control_token.get_secret_value()
    if not expected or not secrets.compare_digest(credentials.credentials, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid bearer token",
        )


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Unauthenticated fast liveness probe (no DB/Redis round-trips)."""
    return {"status": "ok"}


@app.get("/readyz")
async def readyz() -> dict[str, Any]:
    """Readiness probe reporting DB/Redis reachability, paper gate, and leader state."""
    loop: EngineLoop = app.state.engine_loop
    leader: LeaderElector = app.state.leader
    settings: EngineSettings = app.state.settings

    db_ok = False
    redis_ok = False
    try:
        await app.state.redis.ping()
        redis_ok = True
    except (RedisError, OSError, TimeoutError, RuntimeError, ValueError):
        redis_ok = False

    try:
        async with app.state.db_pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        db_ok = True
    except (asyncpg.PostgresError, OSError, TimeoutError, RuntimeError, ValueError):
        db_ok = False

    ready = (
        db_ok
        and redis_ok
        and not loop.ctrl.redis_degraded
        and settings.trading_mode == "paper"
    )
    if not ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "ready": False,
                "db_ok": db_ok,
                "redis_ok": redis_ok,
                "redis_degraded": loop.ctrl.redis_degraded,
                "is_leader": leader.is_leader,
            },
        )
    return {
        "ready": True,
        "db_ok": db_ok,
        "redis_ok": redis_ok,
        "redis_degraded": loop.ctrl.redis_degraded,
        "is_leader": leader.is_leader,
        "fencing_token": leader.fencing_token,
        "trading_mode": settings.trading_mode,
    }


@app.get("/admin/lanes", dependencies=[Depends(require_ops_token)])
async def admin_lanes() -> dict[str, Any]:
    """Bearer-protected per-venue lane state inspection endpoint."""
    loop: EngineLoop = app.state.engine_loop
    leader: LeaderElector = app.state.leader
    lanes_out: dict[str, Any] = {}

    for venue in ORDERED_VENUES:
        lane = loop.lanes[venue]
        lanes_out[venue.value] = {
            "venue": venue.value,
            "halted": lane.halted,
            "global_killed": loop.ctrl.killed,
            "paused": loop.ctrl.paused,
            "redis_degraded": loop.ctrl.redis_degraded,
            "last_bar_ts_ms": lane.last_bar_ms,
            "open_positions": {
                sym: {
                    "qty": str(pos.qty),
                    "avg_entry_price": str(pos.avg_entry_price),
                    "cost_basis": str(pos.cost_basis),
                    "realized_pnl": str(pos.realized_pnl),
                }
                for sym, pos in lane.portfolio.positions.items()
                if pos.qty > 0
            },
            "pending_orders": [
                {
                    "client_order_id": lock.client_order_id,
                    "symbol": lock.symbol,
                    "action": lock.action,
                    "requested_notional": str(lock.requested_notional),
                    "cumulative_filled_qty": str(lock.cumulative_filled_qty),
                    "status": lock.status,
                }
                for lock in lane.portfolio.pending_orders.values()
            ],
            "warmup_bars": {
                sym: lane.buffer.count(venue, sym)
                for sym in loop.universe.get(venue, frozenset())
            },
        }

    return {
        "service": "engine",
        "is_leader": leader.is_leader,
        "fencing_token": leader.fencing_token,
        "global_killed": loop.ctrl.killed,
        "paused": loop.ctrl.paused,
        "redis_degraded": loop.ctrl.redis_degraded,
        "lanes": lanes_out,
    }
