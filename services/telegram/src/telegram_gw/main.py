"""FastAPI application entrypoint, lifespan supervisor, lease:telegram, and health routes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Any

import httpx
import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from common.admin import configure_fastapi_docs_kwargs
from common.bus import create_redis_client
from common.leader import LeaderLease
from common.log import configure_logging
from fastapi import FastAPI, Response, status
from redis.asyncio import Redis
from redis.exceptions import RedisError

from telegram_gw.alerts import run_digest_fallback_scheduler, run_notifications_consumer
from telegram_gw.bridge_reports import run_reports_bridge_consumer
from telegram_gw.bridge_sentiment import run_sentiment_bridge_consumer
from telegram_gw.config import TelegramSettings, load_settings
from telegram_gw.engine import EngineClient
from telegram_gw.executors import ExecutorClientPool
from telegram_gw.router import build_router
from telegram_gw.webhook import create_webhook_router

log = structlog.get_logger(__name__)


class AppState:
    """Shared gateway runtime context attached to `app.state.ctx`."""

    def __init__(
        self,
        settings: TelegramSettings,
        redis: Redis,
        http_client: httpx.AsyncClient,
        executors: ExecutorClientPool,
        engine: EngineClient,
        bot: Bot,
        dp: Dispatcher,
        lease: LeaderLease,
    ) -> None:
        self.settings = settings
        self.redis = redis
        self.http_client = http_client
        self.executors = executors
        self.engine = engine
        self.bot = bot
        self.dp = dp
        self.lease = lease
        self.bg_tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self.bg_tasks.add(task)
        task.add_done_callback(self.bg_tasks.discard)
        return task


async def _run_leader_loops(state: AppState, stop_event: asyncio.Event) -> None:
    """Run outbound consumers and webhook/polling ONLY while holding `lease:telegram`."""
    renew_sleep_s = state.settings.leader_lease_ttl_ms / 3000.0

    while not stop_event.is_set():
        try:
            acquired = await state.lease.acquire()
        except asyncio.CancelledError:
            raise
        except (RedisError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("telegram_lease_acquire_error", error=str(exc))
            await asyncio.sleep(renew_sleep_s)
            continue

        if not acquired:
            await asyncio.sleep(renew_sleep_s)
            continue

        log.info("telegram_leader_acquired", lease_key=state.lease.lease_key)
        if state.settings.telegram_mode == "webhook":
            await state.bot.set_webhook(
                url=f"{state.settings.public_base_url.rstrip('/')}/telegram/webhook",
                secret_token=state.settings.telegram_webhook_secret.get_secret_value(),
                drop_pending_updates=False,
                allowed_updates=["message", "callback_query"],
            )
        else:
            await state.bot.delete_webhook(drop_pending_updates=False)

        children: list[asyncio.Task[None]] = [
            asyncio.create_task(run_notifications_consumer(state), name="cg-telegram"),
            asyncio.create_task(run_digest_fallback_scheduler(state), name="digest-scheduler"),
        ]
        if state.settings.telegram_bridge_reports:
            children.append(
                asyncio.create_task(run_reports_bridge_consumer(state), name="cg-ops-reports")
            )
        if state.settings.telegram_bridge_sentiment:
            children.append(
                asyncio.create_task(
                    run_sentiment_bridge_consumer(state), name="cg-ops-sentiment"
                )
            )
        if state.settings.telegram_mode == "polling":
            children.append(
                asyncio.create_task(
                    state.dp.start_polling(state.bot, handle_signals=False, ctx=state),
                    name="tg-polling",
                )
            )

        try:
            while not stop_event.is_set():
                await asyncio.sleep(renew_sleep_s)
                if not await state.lease.renew():
                    break
        finally:
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)
            log.info("telegram_leader_loops_stopped", lease_key=state.lease.lease_key)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Fail-closed boot, Redis/HTTP/Bot initialization, and graceful SIGTERM handover."""
    settings = load_settings()
    configure_logging(settings.service_name, settings.log_level)

    redis = create_redis_client(settings.redis_url.get_secret_value(), decode_responses=True)
    http_client = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {settings.ops_control_token.get_secret_value()}"},
        timeout=httpx.Timeout(connect=2.0, read=3.0, write=3.0, pool=2.0),
        limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
    )
    executors = ExecutorClientPool(settings.executor_admin_url_map, http_client)
    engine = EngineClient(
        settings.engine_health_url,
        http_client,
        ingest_base_url=settings.ingest_health_url,
    )
    bot = Bot(
        token=settings.telegram_bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN_V2),
    )
    dp = Dispatcher()
    dp.include_router(build_router())
    lease = LeaderLease(
        redis=redis,
        lease_key=f"lease:{settings.service_name}",
        ttl_ms=settings.leader_lease_ttl_ms,
    )

    state = AppState(
        settings=settings,
        redis=redis,
        http_client=http_client,
        executors=executors,
        engine=engine,
        bot=bot,
        dp=dp,
        lease=lease,
    )
    app.state.ctx = state

    stop_event = asyncio.Event()
    supervisor_task = asyncio.create_task(
        _run_leader_loops(state, stop_event), name="leader-supervisor"
    )

    try:
        yield
    finally:
        # Crucial rolling-deploy handover: never delete webhook on SIGTERM.
        stop_event.set()
        supervisor_task.cancel()
        await asyncio.gather(supervisor_task, return_exceptions=True)
        if state.bg_tasks:
            await asyncio.wait(state.bg_tasks, timeout=12.0)
        await lease.release(handover=True)
        await bot.session.close()
        await http_client.aclose()
        await redis.aclose()


def create_app() -> FastAPI:
    """Create the FastAPI gateway application with `/healthz`, `/readyz`, and `/telegram/webhook`."""
    docs_kwargs = configure_fastapi_docs_kwargs(docs_enabled=False)
    application = FastAPI(
        title="BaturTrade Telegram Gateway",
        lifespan=lifespan,
        **docs_kwargs,
    )
    application.include_router(create_webhook_router())

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Unauthenticated fast liveness check (no dependency round-trips)."""
        return {"status": "ok"}

    @application.get("/readyz")
    async def readyz(response: Response) -> dict[str, object]:
        """Readiness check reporting Redis reachability and `lease:telegram` status."""
        ctx: AppState = application.state.ctx
        try:
            pong = bool(await ctx.redis.ping())
        except (RedisError, OSError, TimeoutError, RuntimeError):
            pong = False
        if not pong:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ready" if pong else "degraded",
            "redis": pong,
            "is_leader": ctx.lease.is_held,
            "mode": ctx.settings.telegram_mode,
        }

    return application


app = create_app()
