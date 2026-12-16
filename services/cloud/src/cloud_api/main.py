"""Unified FastAPI Cloud entrypoint running ingest, engine, 4 paper executors, and Telegram webhook."""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
import httpx
import redis.asyncio as aioredis
import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from fastapi import FastAPI, HTTPException, Request, Response, status
from pydantic import SecretStr
from redis.exceptions import RedisError

from common.admin import configure_fastapi_docs_kwargs
from common.bus import create_redis_client
from common.db import create_db_pool
from common.leader import LeaderElector, LeaderLease, LeaderLeaseSupervisor, resolve_lease_key
from common.log import configure_logging
from common.paper_gate import assert_paper_trading_mode
from engine.config import EngineSettings
from engine.loop.engine import EngineLoop
from engine.main import app as engine_sub_app
from engine.main import supervise_task as engine_supervise_task
from engine.strategies.loader import DEFAULT_STRATEGY_MODULE, load_strategy_factory
from executor.adapters import build_adapter
from executor.config import ExecutorSettings
from executor.domain import Venue
from executor.main import ExecutorRuntime, bind_runtime_to_app
from executor.main import create_app as create_executor_app
from executor.persist import (
    HeartbeatWriter,
    PortfolioSnapshotWriter,
    PostgresExecutionWriter,
    PostgresOrderStore,
    PriceRepository,
)
from ingest.config import IngestSettings
from ingest.main import IngestRuntime, run_leader_session
from ingest.main import app as ingest_sub_app
from telegram_gw.config import TelegramSettings
from telegram_gw.engine import EngineClient
from telegram_gw.executors import ExecutorClientPool
from telegram_gw.main import AppState as TelegramAppState
from telegram_gw.main import _run_leader_loops as run_telegram_leader_loops
from telegram_gw.router import build_router as build_telegram_router
from telegram_gw.webhook import create_webhook_router

log = structlog.get_logger(__name__)

_VENUE_SPECS: tuple[tuple[Venue, str, tuple[str, ...]], ...] = (
    (Venue.ALPACA_PAPER, "alpaca", ("ALPACA_API_KEY", "ALPACA_API_SECRET")),
    (Venue.BINANCE_TESTNET, "binance", ("BINANCE_API_KEY", "BINANCE_API_SECRET")),
    (Venue.BYBIT_TESTNET, "bybit", ("BYBIT_API_KEY", "BYBIT_API_SECRET")),
    (Venue.OKX_DEMO, "okx", ("OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE")),
)


def _has_env(name: str) -> bool:
    return bool(os.environ.get(name, "").strip())


def _is_cloud_database_configured() -> bool:
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        return False
    # Avoid attempting to dial local docker hostname 'postgres' inside FastAPI Cloud
    return "@postgres:" not in dsn and "@localhost:" not in dsn


def _resolve_enabled_venues() -> frozenset[Venue]:
    """Return venues enabled in CloudRuntime (`CLOUD_ENABLED_VENUES` CSV, default: all 4)."""
    raw = os.environ.get("CLOUD_ENABLED_VENUES", "").strip()
    if not raw:
        return frozenset(v for v, _, _ in _VENUE_SPECS)
    selected: set[Venue] = set()
    for token in raw.split(","):
        cleaned = token.strip().lower()
        if not cleaned:
            continue
        try:
            selected.add(Venue(cleaned))
        except ValueError:
            log.warning("cloud_enabled_venues_unknown_token", token=cleaned)
    return frozenset(selected) if selected else frozenset(v for v, _, _ in _VENUE_SPECS)


def _strategy_mode_label(strategy_module: str) -> str:
    if not strategy_module or strategy_module == DEFAULT_STRATEGY_MODULE:
        return "symbolic_stub"
    return "custom"


def _verify_ops_bearer(request: Request) -> None:
    expected = os.environ.get("OPS_CONTROL_TOKEN", "").strip()
    auth = request.headers.get("authorization", "")
    parts = auth.split(" ", 1)
    provided = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    if not expected or not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthorized",
        )


def _resolve_engine_strategy_module() -> str:
    requested = os.environ.get("ENGINE_STRATEGY_MODULE", "").strip() or DEFAULT_STRATEGY_MODULE
    try:
        load_strategy_factory(requested)
        return requested
    except (ImportError, AttributeError, ValueError, TypeError) as exc:
        log.warning(
            "cloud_engine_strategy_fallback",
            requested=requested,
            fallback=DEFAULT_STRATEGY_MODULE,
            error=str(exc),
        )
        return DEFAULT_STRATEGY_MODULE


class CloudRuntime:
    """Lifecycle container for all co-located BaturTrade services."""

    def __init__(self, root_app: FastAPI, executor_apps: dict[Venue, FastAPI]) -> None:
        self.root_app = root_app
        self.executor_apps = executor_apps
        self.mode: str = "standby"
        self.standby_reason: str = ""
        self.db_pool: asyncpg.Pool | None = None
        self.db_backfill_pool: asyncpg.Pool | None = None
        self.redis: aioredis.Redis | None = None

        self.ingest_rt: IngestRuntime | None = None
        self.engine_stop: asyncio.Event | None = None
        self.engine_tasks: list[asyncio.Task[None]] = []
        self.engine_leader: LeaderElector | None = None
        self.engine_loop: EngineLoop | None = None
        self.strategy_module: str = ""
        self.enabled_venues: frozenset[Venue] = _resolve_enabled_venues()
        self.executor_runtimes: dict[Venue, ExecutorRuntime] = {}

        self.telegram_state: TelegramAppState | None = None
        self.telegram_stop: asyncio.Event | None = None
        self.telegram_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        trading_mode = os.environ.get("TRADING_MODE", "paper").strip() or "paper"
        assert_paper_trading_mode(trading_mode)
        configure_logging("baturtrade-api", os.environ.get("LOG_LEVEL", "INFO"))

        missing: list[str] = []
        if not _is_cloud_database_configured():
            missing.append("DATABASE_URL (Supabase pooler :6543)")
        if not _has_env("REDIS_URL"):
            missing.append("REDIS_URL")
        if not _has_env("OPS_CONTROL_TOKEN"):
            missing.append("OPS_CONTROL_TOKEN")

        if missing:
            self.mode = "standby"
            self.standby_reason = f"Missing cloud env vars: {', '.join(missing)}"
            log.warning("cloud_runtime_standby", missing=missing)
            return

        database_url = os.environ["DATABASE_URL"].strip()
        redis_url = os.environ["REDIS_URL"].strip()
        ops_token = os.environ["OPS_CONTROL_TOKEN"].strip()

        try:
            self.db_pool = await create_db_pool(
                database_url,
                min_size=1,
                max_size=6,
                command_timeout=15.0,
                statement_cache_size=0,
            )
            self.db_backfill_pool = await create_db_pool(
                database_url,
                min_size=1,
                max_size=2,
                command_timeout=30.0,
                statement_cache_size=0,
            )
            self.redis = create_redis_client(
                redis_url,
                decode_responses=True,
                max_connections=20,
            )
            await self.redis.ping()
        except (asyncpg.PostgresError, RedisError, OSError, TimeoutError, ValueError, RuntimeError) as exc:
            self.mode = "degraded"
            self.standby_reason = f"Infrastructure connection failed: {exc}"
            log.error("cloud_runtime_infra_connect_failed", error=str(exc))
            await self._close_infra()
            return

        # 1. Start Ingest (4 public exchange WS streams -> Supabase + Redis)
        await self._start_ingest(database_url=database_url, redis_url=redis_url, ops_token=ops_token)

        # 2. Start Decision Engine (Redis consumer -> order intents)
        await self._start_engine(database_url=database_url, redis_url=redis_url, ops_token=ops_token)

        # 3. Start configured venue Executors (up to 4 isolated paper books)
        await self._start_executors(
            database_url=database_url,
            redis_url=redis_url,
            ops_token=ops_token,
        )

        # 4. Start Telegram Gateway (webhook mode if bot token + public URL configured)
        await self._start_telegram(redis_url=redis_url, ops_token=ops_token)

        self.mode = "active"
        self.standby_reason = ""
        log.info(
            "cloud_runtime_started",
            enabled_venues=sorted(v.value for v in self.enabled_venues),
            executors=sorted(v.value for v in self.executor_runtimes),
            strategy_mode=_strategy_mode_label(self.strategy_module),
            telegram_active=self.telegram_state is not None,
        )

    async def _start_ingest(
        self,
        *,
        database_url: str,
        redis_url: str,
        ops_token: str,
    ) -> None:
        assert self.db_pool is not None
        assert self.db_backfill_pool is not None
        assert self.redis is not None

        ingest_kwargs: dict[str, Any] = {
            "service_name": "ingest",
            "trading_mode": "paper",
            "database_url": database_url,
            "redis_url": redis_url,
            "ops_control_token": ops_token,
        }
        if Venue.ALPACA_PAPER not in self.enabled_venues:
            ingest_kwargs["symbols_alpaca_paper"] = []
        if Venue.BINANCE_TESTNET not in self.enabled_venues:
            ingest_kwargs["symbols_binance_testnet"] = []
        if Venue.BYBIT_TESTNET not in self.enabled_venues:
            ingest_kwargs["symbols_bybit_testnet"] = []
        if Venue.OKX_DEMO not in self.enabled_venues:
            ingest_kwargs["symbols_okx_demo"] = []

        settings = IngestSettings(**ingest_kwargs)
        settings.validate_boot()
        rt = IngestRuntime(settings)
        rt.pool_live = self.db_pool
        rt.pool_backfill = self.db_backfill_pool
        rt.redis = self.redis
        ingest_sub_app.state.rt = rt

        rt.lease = LeaderLeaseSupervisor(
            self.redis,
            resolve_lease_key("ingest"),
            ttl_ms=settings.leader_lease_ttl_ms,
            worker_factory=lambda token: [run_leader_session(rt, token)],
        )
        await rt.lease.start()
        self.ingest_rt = rt

    async def _start_engine(
        self,
        *,
        database_url: str,
        redis_url: str,
        ops_token: str,
    ) -> None:
        assert self.db_pool is not None
        assert self.redis is not None

        strategy_module = _resolve_engine_strategy_module()
        self.strategy_module = strategy_module
        max_live_age_raw = os.environ.get("ENGINE_MAX_LIVE_BAR_AGE_MS", "180000").strip()
        try:
            max_live_age_ms = max(0, int(max_live_age_raw))
        except ValueError:
            max_live_age_ms = 180_000
        settings = EngineSettings(
            environment="cloud",
            service_name="engine",
            trading_mode="paper",
            database_url=database_url,
            redis_url=redis_url,
            ops_control_token=SecretStr(ops_token),
            engine_strategy_module=strategy_module,
            engine_max_live_bar_age_ms=max_live_age_ms,
        )
        leader = LeaderElector(
            redis=self.redis,
            key=resolve_lease_key("engine"),
            ttl_ms=settings.leader_lease_ttl_ms,
        )
        engine_loop = EngineLoop(
            settings=settings,
            redis_client=self.redis,
            db_pool=self.db_pool,
            leader=leader,
        )
        await engine_loop.ensure_consumer_groups()
        leader.on_acquire(engine_loop.restore_all_lanes_from_db)

        stop_event = asyncio.Event()
        tasks = [
            asyncio.create_task(
                engine_supervise_task("leader_lease", leader.run, stop_event),
                name="cloud-engine-leader",
            ),
            asyncio.create_task(
                engine_supervise_task(
                    "kill_keys_poller", engine_loop.ctrl.poll_kill_keys_loop, stop_event
                ),
                name="cloud-engine-kill-poll",
            ),
            asyncio.create_task(
                engine_supervise_task(
                    "cg_decision_consumer", engine_loop.run_consumers, stop_event
                ),
                name="cloud-engine-consumer",
            ),
            asyncio.create_task(
                engine_supervise_task("ops_heartbeat", engine_loop.heartbeat.run, stop_event),
                name="cloud-engine-hb",
            ),
        ]

        engine_sub_app.state.settings = settings
        engine_sub_app.state.redis = self.redis
        engine_sub_app.state.db_pool = self.db_pool
        engine_sub_app.state.leader = leader
        engine_sub_app.state.engine_loop = engine_loop

        self.engine_leader = leader
        self.engine_loop = engine_loop
        self.engine_stop = stop_event
        self.engine_tasks = tasks

    async def _start_executors(
        self,
        *,
        database_url: str,
        redis_url: str,
        ops_token: str,
    ) -> None:
        assert self.db_pool is not None
        assert self.redis is not None

        for venue, short, required_keys in _VENUE_SPECS:
            if venue not in self.enabled_venues:
                log.info("cloud_executor_skipped_disabled_venue", venue=venue.value)
                continue
            if not all(_has_env(k) for k in required_keys):
                log.warning(
                    "cloud_executor_skipped_missing_keys",
                    venue=venue.value,
                    required_keys=list(required_keys),
                )
                continue

            settings = ExecutorSettings(  # type: ignore[call-arg]
                environment="cloud",
                trading_mode="paper",
                executor_broker=venue,
                service_name=f"executor-{short}",
                ops_control_token=SecretStr(ops_token),
                database_url=SecretStr(database_url),
                redis_url=SecretStr(redis_url),
            )
            price_repo = PriceRepository(self.db_pool)
            order_store = PostgresOrderStore(self.db_pool, venue=venue)
            exec_writer = PostgresExecutionWriter(self.db_pool, venue=venue)
            snapshot_writer = PortfolioSnapshotWriter(self.db_pool)
            heartbeat_writer = HeartbeatWriter(self.db_pool)
            adapter = build_adapter(settings, price_repo=price_repo, order_store=order_store)

            runtime = ExecutorRuntime(
                settings=settings,
                redis=self.redis,
                order_store=order_store,
                exec_writer=exec_writer,
                price_repo=price_repo,
                snapshot_writer=snapshot_writer,
                heartbeat_writer=heartbeat_writer,
                adapter=adapter,
            )
            sub_app = self.executor_apps[venue]
            bind_runtime_to_app(sub_app, runtime)
            sub_app.state.db_pool = self.db_pool
            sub_app.state.redis = self.redis
            await runtime.start()
            self.executor_runtimes[venue] = runtime

    async def _start_telegram(self, *, redis_url: str, ops_token: str) -> None:
        assert self.redis is not None
        if not (_has_env("TELEGRAM_BOT_TOKEN") and _has_env("TELEGRAM_CHAT_ID") and _has_env("TELEGRAM_ALLOWED_USER_IDS")):
            log.warning("cloud_telegram_skipped_missing_env")
            return

        public_base = os.environ.get("PUBLIC_BASE_URL", "").strip()
        mode = os.environ.get("TELEGRAM_MODE", "webhook").strip().lower()
        if mode == "webhook" and not public_base.startswith("https://"):
            log.warning(
                "cloud_telegram_skipped_missing_public_url",
                detail="Set PUBLIC_BASE_URL=https://<your-app>.fastapicloud.dev for webhook mode",
            )
            return

        internal_base = "http://batur-cloud.internal"
        executor_urls = ",".join(
            f"{venue.value}={internal_base}/executors/{venue.value}"
            for venue, _, _ in _VENUE_SPECS
        )

        settings = TelegramSettings(  # type: ignore[call-arg]
            service_name="telegram",
            trading_mode="paper",
            telegram_mode="webhook" if mode == "webhook" else "polling",
            public_base_url=public_base,
            redis_url=SecretStr(redis_url),
            ops_control_token=SecretStr(ops_token),
            telegram_bot_token=SecretStr(os.environ["TELEGRAM_BOT_TOKEN"].strip()),
            telegram_webhook_secret=SecretStr(os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()),
            telegram_allowed_user_ids_raw=os.environ["TELEGRAM_ALLOWED_USER_IDS"].strip(),
            telegram_chat_id=int(os.environ["TELEGRAM_CHAT_ID"].strip()),
            executor_admin_urls=executor_urls,
            engine_health_url=f"{internal_base}/engine",
            ingest_health_url=f"{internal_base}/ingest",
            allow_colocated_cloud=True,
        )

        # In-process ASGI transport avoids single-worker self-HTTP deadlocks
        http_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.root_app),
            base_url=internal_base,
            headers={"Authorization": f"Bearer {ops_token}"},
            timeout=httpx.Timeout(connect=2.0, read=5.0, write=5.0, pool=2.0),
        )
        executors_pool = ExecutorClientPool(settings.executor_admin_url_map, http_client)
        engine_client = EngineClient(
            settings.engine_health_url,
            http_client,
            ingest_base_url=settings.ingest_health_url,
        )
        bot = Bot(
            token=settings.telegram_bot_token.get_secret_value(),
            default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN_V2),
        )
        dp = Dispatcher()
        dp.include_router(build_telegram_router())
        lease = LeaderLease(
            redis=self.redis,
            lease_key="lease:telegram",
            ttl_ms=settings.leader_lease_ttl_ms,
        )

        state = TelegramAppState(
            settings=settings,
            redis=self.redis,
            http_client=http_client,
            executors=executors_pool,
            engine=engine_client,
            bot=bot,
            dp=dp,
            lease=lease,
        )
        self.root_app.state.ctx = state
        stop_event = asyncio.Event()
        self.telegram_state = state
        self.telegram_stop = stop_event
        self.telegram_task = asyncio.create_task(
            run_telegram_leader_loops(state, stop_event),
            name="cloud-telegram-leader",
        )

    async def shutdown(self) -> None:
        # 1. Gracefully drain executors first (preserves resting orders on rolling deploy)
        for runtime in self.executor_runtimes.values():
            with contextlib.suppress(Exception):
                await runtime.shutdown()
        self.executor_runtimes.clear()

        # 2. Stop Telegram gateway without deleting webhook
        if self.telegram_stop is not None:
            self.telegram_stop.set()
        if self.telegram_task is not None:
            self.telegram_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.telegram_task
        if self.telegram_state is not None:
            if self.telegram_state.bg_tasks:
                await asyncio.wait(self.telegram_state.bg_tasks, timeout=8.0)
            with contextlib.suppress(Exception):
                await self.telegram_state.lease.release(handover=True)
            with contextlib.suppress(Exception):
                await self.telegram_state.bot.session.close()
            with contextlib.suppress(Exception):
                await self.telegram_state.http_client.aclose()

        # 3. Stop Decision Engine
        if self.engine_stop is not None:
            self.engine_stop.set()
        for task in self.engine_tasks:
            task.cancel()
        if self.engine_tasks:
            await asyncio.gather(*self.engine_tasks, return_exceptions=True)
        if self.engine_leader is not None:
            with contextlib.suppress(Exception):
                await self.engine_leader.release()

        # 4. Stop Ingest
        if self.ingest_rt is not None and self.ingest_rt.lease is not None:
            with contextlib.suppress(Exception):
                await self.ingest_rt.lease.stop()

        await self._close_infra()

    async def _close_infra(self) -> None:
        if self.redis is not None:
            with contextlib.suppress(Exception):
                await self.redis.aclose()
            self.redis = None
        if self.db_backfill_pool is not None:
            with contextlib.suppress(Exception):
                await self.db_backfill_pool.close()
            self.db_backfill_pool = None
        if self.db_pool is not None:
            with contextlib.suppress(Exception):
                await self.db_pool.close()
            self.db_pool = None


def create_app() -> FastAPI:
    executor_apps: dict[Venue, FastAPI] = {
        venue: create_executor_app(use_lifespan=False) for venue, _, _ in _VENUE_SPECS
    }

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        rt = CloudRuntime(application, executor_apps)
        application.state.cloud = rt
        await rt.start()
        try:
            yield
        finally:
            await rt.shutdown()

    docs_kwargs = configure_fastapi_docs_kwargs()
    application = FastAPI(
        title="BaturTrade Cloud API",
        version="0.1.0",
        lifespan=lifespan,
        **docs_kwargs,
    )

    # Mount sub-services cleanly
    application.mount("/ingest", ingest_sub_app)
    application.mount("/engine", engine_sub_app)
    for venue, sub_app in executor_apps.items():
        application.mount(f"/executors/{venue.value}", sub_app)

    # Mount Telegram webhook directly at /telegram/webhook
    application.include_router(create_webhook_router())

    @application.get("/")
    async def root() -> dict[str, str]:
        return {
            "service": "baturtrade-api",
            "mode": "paper",
            "health": "/healthz",
            "ready": "/readyz",
        }

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Fast unauthenticated liveness check for FastAPI Cloud."""
        return {"status": "ok"}

    @application.get("/readyz")
    async def readyz(response: Response) -> dict[str, Any]:
        rt: CloudRuntime | None = getattr(application.state, "cloud", None)
        if rt is None or rt.mode != "active" or rt.db_pool is None or rt.redis is None:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {
                "status": rt.mode if rt else "starting",
                "ready": False,
                "reason": rt.standby_reason if rt else "initializing",
            }

        db_ok = False
        redis_ok = False
        with contextlib.suppress(Exception):
            await rt.db_pool.fetchval("SELECT 1")
            db_ok = True
        with contextlib.suppress(Exception):
            redis_ok = bool(await rt.redis.ping())

        ready = db_ok and redis_ok
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

        return {
            "status": "ready" if ready else "degraded",
            "ready": ready,
            "db_ok": db_ok,
            "redis_ok": redis_ok,
            "strategy_mode": _strategy_mode_label(rt.strategy_module),
            "enabled_venues": sorted(v.value for v in rt.enabled_venues),
            "ingest_leader": bool(rt.ingest_rt and rt.ingest_rt.lease and rt.ingest_rt.lease.is_leader),
            "engine_leader": bool(rt.engine_leader and rt.engine_leader.is_leader),
            "executors": {
                venue.value: bool(exec_rt.lease.is_leader)
                for venue, exec_rt in rt.executor_runtimes.items()
            },
            "telegram_leader": bool(rt.telegram_state and rt.telegram_state.lease.is_held),
        }

    @application.api_route("/ops/wake", methods=["GET", "POST"])
    async def ops_wake(request: Request, response: Response) -> dict[str, Any]:
        """Authenticated wake-up & readiness probe for quota-friendly scheduled sessions."""
        _verify_ops_bearer(request)
        rt: CloudRuntime | None = getattr(application.state, "cloud", None)
        if rt is None or rt.mode != "active" or rt.db_pool is None or rt.redis is None:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {
                "status": rt.mode if rt else "starting",
                "ready": False,
                "reason": rt.standby_reason if rt else "initializing",
            }

        # Give fresh cold-start leases a few seconds to acquire before returning status
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            ingest_ok = bool(rt.ingest_rt and rt.ingest_rt.lease and rt.ingest_rt.lease.is_leader)
            engine_ok = bool(rt.engine_leader and rt.engine_leader.is_leader)
            execs_ok = all(exec_rt.lease.is_leader for exec_rt in rt.executor_runtimes.values())
            if ingest_ok and engine_ok and execs_ok:
                break
            await asyncio.sleep(0.3)

        db_ok = False
        redis_ok = False
        with contextlib.suppress(Exception):
            await rt.db_pool.fetchval("SELECT 1")
            db_ok = True
        with contextlib.suppress(Exception):
            redis_ok = bool(await rt.redis.ping())

        warmup_bars: dict[str, dict[str, int]] = {}
        if rt.engine_loop is not None:
            for lane_venue, lane in rt.engine_loop.lanes.items():
                syms = sorted(rt.engine_loop.universe.get(lane_venue, frozenset()))
                warmup_bars[lane_venue.value] = {
                    sym: lane.buffer.count(lane_venue, sym) for sym in syms
                }

        ready = db_ok and redis_ok
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

        return {
            "status": "awake" if ready else "degraded",
            "ready": ready,
            "db_ok": db_ok,
            "redis_ok": redis_ok,
            "strategy_mode": _strategy_mode_label(rt.strategy_module),
            "enabled_venues": sorted(v.value for v in rt.enabled_venues),
            "ingest_leader": bool(rt.ingest_rt and rt.ingest_rt.lease and rt.ingest_rt.lease.is_leader),
            "engine_leader": bool(rt.engine_leader and rt.engine_leader.is_leader),
            "executors": {
                venue.value: {
                    "leader": bool(exec_rt.lease.is_leader),
                    "broker_ready": bool(exec_rt.risk_engine.broker_ready),
                    "ws_connected": bool(
                        exec_rt.oms.ws_connected
                        or getattr(exec_rt.adapter, "ws_connected", False)
                    ),
                    "open_orders": exec_rt.oms.open_orders_count(),
                }
                for venue, exec_rt in rt.executor_runtimes.items()
            },
            "warmup_bars": warmup_bars,
            "telegram_leader": bool(rt.telegram_state and rt.telegram_state.lease.is_held),
        }

    return application


app = create_app()
