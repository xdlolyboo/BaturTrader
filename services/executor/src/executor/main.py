"""FastAPI entrypoint, lifespan orchestration, leader lease handover, and health routes."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import structlog
from fastapi import FastAPI, Request, Response, status

from common.admin import assert_ops_token_configured, configure_fastapi_docs_kwargs
from common.bus import create_redis_pool
from common.db import create_db_pool
from common.leader import LeaderLease, resolve_lease_key
from common.log import configure_logging
from common.paper_gate import assert_paper_trading_mode
from executor.adapters import build_adapter
from executor.adapters.base import ExtendedBrokerAdapter
from executor.admin import HealthzResponse, ReadyzResponse, admin_router
from executor.bus_workers import (
    EgressPublishers,
    EmergencyControlConsumer,
    OrderRequestConsumer,
)
from executor.config import ExecutorSettings
from executor.domain import ExecutorError
from executor.oms import OMSEngine
from executor.persist import (
    HeartbeatWriter,
    PortfolioSnapshotWriter,
    PostgresExecutionWriter,
    PostgresOrderStore,
    PriceRepository,
)
from executor.reconcile import OrderPoller, Reconciler
from executor.risk import KillSwitchManager, PauseManager, PreTradeRiskEngine
from executor.supervisor import supervise_task

log = structlog.get_logger(__name__)


async def _heartbeat_loop(
    *,
    redis: Any,
    oms: OMSEngine,
    interval_s: float = 5.0,
) -> None:
    key = f"ops:executor:heartbeat:{oms.venue.value}"
    while not oms.draining and oms.lease.is_leader:
        await redis.set(key, str(int(time.time() * 1000)), ex=30)
        await asyncio.sleep(interval_s)


class ExecutorRuntime:
    """Coordinates leader-gated execution loops and graceful SIGTERM deploy handover."""

    def __init__(
        self,
        *,
        settings: ExecutorSettings,
        redis: Any,
        order_store: Any,
        exec_writer: Any,
        price_repo: Any,
        snapshot_writer: Any,
        heartbeat_writer: Any,
        adapter: ExtendedBrokerAdapter,
        lease: LeaderLease | None = None,
    ) -> None:
        self.settings = settings
        self.venue = settings.executor_broker
        self.redis = redis
        self.order_store = order_store
        self.exec_writer = exec_writer
        self.price_repo = price_repo
        self.snapshot_writer = snapshot_writer
        self.heartbeat_writer = heartbeat_writer
        self.adapter = adapter

        self.egress = EgressPublishers(redis)
        self.kill_switch = KillSwitchManager(redis, venue=self.venue)
        self.pause_mgr = PauseManager(redis)
        self.risk_engine = PreTradeRiskEngine(
            settings=settings,
            venue=self.venue,
            adapter=adapter,
            price_repo=price_repo,
            order_store=order_store,
            kill_switch=self.kill_switch,
            pause_mgr=self.pause_mgr,
            notify_pub=self.egress.notifications,
        )
        lease_key = resolve_lease_key(settings.service_name, self.venue.value)
        self.lease = lease or LeaderLease(
            redis=redis,
            lease_key=lease_key,
            ttl_ms=settings.leader_lease_ttl_ms,
        )
        self.oms = OMSEngine(
            venue=self.venue,
            adapter=adapter,
            order_store=order_store,
            exec_writer=exec_writer,
            risk_engine=self.risk_engine,
            kill_switch=self.kill_switch,
            pause_mgr=self.pause_mgr,
            lease=self.lease,
            report_pub=self.egress.reports,
            notify_pub=self.egress.notifications,
            disconnect_cancel_threshold_sec=settings.disconnect_cancel_threshold_sec,
        )
        self.poller = OrderPoller(
            oms=self.oms,
            adapter=adapter,
            interval_ms=settings.executor_order_poll_interval_ms,
        )
        self.reconciler = Reconciler(
            oms=self.oms,
            adapter=adapter,
            order_store=order_store,
            snapshot_writer=snapshot_writer,
            heartbeat_writer=heartbeat_writer,
            service_name=settings.service_name,
            interval_s=settings.executor_reconcile_interval_s,
            pnl_notify_interval_s=settings.executor_pnl_notify_interval_s,
        )
        self.request_consumer = OrderRequestConsumer(
            redis=redis,
            venue=self.venue,
            oms=self.oms,
            consumer_name=self.lease.instance_id,
        )
        self.emergency_consumer = EmergencyControlConsumer(
            redis=redis,
            venue=self.venue,
            kill_switch=self.kill_switch,
            pause_mgr=self.pause_mgr,
            adapter=adapter,
            notify_pub=self.egress.notifications,
            consumer_name=self.lease.instance_id,
        )

        self._stop_event = asyncio.Event()
        self._lease_task: asyncio.Task[None] | None = None
        self._emergency_task: asyncio.Task[None] | None = None
        self._leader_tasks: list[asyncio.Task[None]] = []
        self._leader_lock = asyncio.Lock()

        self.lease.on_acquire(self._on_lease_acquire)
        self.lease.on_lost(self._on_lease_lost)

    async def start(self) -> None:
        self._emergency_task = asyncio.create_task(
            supervise_task(
                "emergency_control_consumer",
                self.emergency_consumer.run_forever,
                venue=self.venue,
                kill_switch=self.kill_switch,
                adapter=self.adapter,
                notify_pub=self.egress.notifications,
                critical=False,
            ),
            name=f"emergency-{self.venue.value}",
        )
        self._lease_task = asyncio.create_task(
            self.lease.run(self._stop_event),
            name=f"lease-{self.venue.value}",
        )

    async def _on_lease_acquire(self, _fencing_token: int) -> None:
        async with self._leader_lock:
            if self._stop_event.is_set() or self.oms.draining or not self.lease.is_leader:
                return
            await self.kill_switch.get_states()
            await self.oms.load_open_orders()
            try:
                await self.adapter.connect()
                await self.poller.catch_up_once()
                if self.settings.executor_cancel_on_start:
                    await self.adapter.cancel_all_open_orders()
                await self.reconciler.reconcile_once()
                self.risk_engine.broker_ready = True
            except asyncio.CancelledError:
                raise
            except (
                httpx.HTTPError,
                ExecutorError,
                OSError,
                TimeoutError,
                RuntimeError,
                ValueError,
            ) as exc:
                self.risk_engine.broker_ready = False
                log.warning(
                    "executor_initial_connect_degraded",
                    venue=self.venue.value,
                    error=str(exc),
                )
                if self.heartbeat_writer is not None:
                    with contextlib.suppress(Exception):
                        await self.heartbeat_writer.upsert_heartbeat(
                            service_name=self.settings.service_name,
                            venue=self.venue,
                            status="degraded",
                            ws_connected=False,
                        )

            self._leader_tasks = [
                asyncio.create_task(
                    supervise_task(
                        "order_poll_2s",
                        self.poller.run_forever,
                        venue=self.venue,
                        kill_switch=self.kill_switch,
                        adapter=self.adapter,
                        notify_pub=self.egress.notifications,
                    ),
                    name=f"poll-{self.venue.value}",
                ),
                asyncio.create_task(
                    supervise_task(
                        "reconcile_15s",
                        self.reconciler.run_forever,
                        venue=self.venue,
                        kill_switch=self.kill_switch,
                        adapter=self.adapter,
                        notify_pub=self.egress.notifications,
                    ),
                    name=f"reconcile-{self.venue.value}",
                ),
                asyncio.create_task(
                    supervise_task(
                        "private_ws_stream",
                        lambda: self.oms.run_private_ws_with_disconnect_guard(
                            catch_up_fn=self._catch_up_void
                        ),
                        venue=self.venue,
                        kill_switch=self.kill_switch,
                        adapter=self.adapter,
                        notify_pub=self.egress.notifications,
                    ),
                    name=f"ws-{self.venue.value}",
                ),
                asyncio.create_task(
                    supervise_task(
                        "order_requests_consumer",
                        self.request_consumer.run_forever,
                        venue=self.venue,
                        kill_switch=self.kill_switch,
                        adapter=self.adapter,
                        notify_pub=self.egress.notifications,
                    ),
                    name=f"req-{self.venue.value}",
                ),
                asyncio.create_task(
                    supervise_task(
                        "heartbeat_5s",
                        lambda: _heartbeat_loop(redis=self.redis, oms=self.oms),
                        venue=self.venue,
                        kill_switch=self.kill_switch,
                        adapter=self.adapter,
                        notify_pub=self.egress.notifications,
                        critical=False,
                    ),
                    name=f"hb-{self.venue.value}",
                ),
            ]

    async def _catch_up_void(self) -> None:
        await self.poller.catch_up_once()

    async def _on_lease_lost(self, _fencing_token: int) -> None:
        await self._cancel_leader_tasks()

    async def _cancel_leader_tasks(self) -> None:
        if not self._leader_tasks:
            return
        for task in self._leader_tasks:
            task.cancel()
        await asyncio.gather(*self._leader_tasks, return_exceptions=True)
        self._leader_tasks.clear()

    async def shutdown(self) -> None:
        """Graceful SIGTERM handover: drain in-flight submits, close WS, release lease.

        NEVER calls adapter.cancel_all_open_orders().
        """
        log.info("executor_handover_shutdown_start", venue=self.venue.value)
        self.oms.draining = True
        self.lease.is_handover = True
        self.request_consumer.stop_draining()
        self.emergency_consumer.stop()
        self._stop_event.set()

        # Drain in-flight HTTP submit_order calls up to EXECUTOR_DRAIN_TIMEOUT_S
        await self.oms.wait_in_flight_submits(timeout=self.settings.executor_drain_timeout_s)

        await self._cancel_leader_tasks()
        for t in (self._lease_task, self._emergency_task):
            if t is not None:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t

        await self.lease.release(handover=True)
        await self.adapter.close()
        log.info("executor_handover_shutdown_complete", venue=self.venue.value)


def bind_runtime_to_app(app: FastAPI, runtime: ExecutorRuntime) -> None:
    """Attach runtime components to app.state for /admin/* and /readyz routes."""
    app.state.settings = runtime.settings
    app.state.venue = runtime.venue
    app.state.adapter = runtime.adapter
    app.state.order_store = runtime.order_store
    app.state.kill_switch = runtime.kill_switch
    app.state.pause_mgr = runtime.pause_mgr
    app.state.oms = runtime.oms
    app.state.lease = runtime.lease
    app.state.notify_pub = runtime.egress.notifications
    app.state.runtime = runtime


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = ExecutorSettings()  # type: ignore[call-arg]
    assert_paper_trading_mode(settings.trading_mode)
    assert_ops_token_configured(settings.ops_control_token.get_secret_value())
    configure_logging(settings.service_name, settings.log_level)

    db_pool = await create_db_pool(
        settings.database_url.get_secret_value(),
        min_size=1,
        max_size=4,
        statement_cache_size=0,
    )
    redis_client = create_redis_pool(
        settings.redis_url.get_secret_value(), max_connections=8
    )

    price_repo = PriceRepository(db_pool)
    order_store = PostgresOrderStore(db_pool, venue=settings.executor_broker)
    exec_writer = PostgresExecutionWriter(db_pool, venue=settings.executor_broker)
    snapshot_writer = PortfolioSnapshotWriter(db_pool)
    heartbeat_writer = HeartbeatWriter(db_pool)
    adapter = build_adapter(settings, price_repo=price_repo, order_store=order_store)

    runtime = ExecutorRuntime(
        settings=settings,
        redis=redis_client,
        order_store=order_store,
        exec_writer=exec_writer,
        price_repo=price_repo,
        snapshot_writer=snapshot_writer,
        heartbeat_writer=heartbeat_writer,
        adapter=adapter,
    )
    bind_runtime_to_app(app, runtime)
    app.state.db_pool = db_pool
    app.state.redis = redis_client

    await runtime.start()
    try:
        yield
    finally:
        await runtime.shutdown()
        await redis_client.aclose()
        await db_pool.close()


def create_app(*, use_lifespan: bool = True) -> FastAPI:
    docs_kwargs = configure_fastapi_docs_kwargs()
    application = FastAPI(
        title="BaturTrade Execution Engine",
        version="0.1.0",
        lifespan=lifespan if use_lifespan else None,
        **docs_kwargs,
    )
    application.include_router(admin_router)

    @application.get("/healthz", response_model=HealthzResponse, tags=["health"])
    async def healthz() -> HealthzResponse:
        return HealthzResponse(status="ok")

    @application.get("/readyz", response_model=ReadyzResponse, tags=["health"])
    async def readyz(request: Request, response: Response) -> ReadyzResponse:
        db_ok = await request.app.state.order_store.ping()
        redis_ok = await request.app.state.kill_switch.ping()
        venue_armed, global_armed = await request.app.state.kill_switch.get_states()
        paused = await request.app.state.pause_mgr.is_paused()
        lease: LeaderLease = request.app.state.lease
        ready = db_ok and redis_ok
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyzResponse(
            status="ready" if ready else "degraded",
            venue=request.app.state.venue,
            db_ok=db_ok,
            redis_ok=redis_ok,
            is_leader=lease.is_leader,
            fencing_token=lease.fencing_token,
            kill_armed=(venue_armed or global_armed),
            global_kill_armed=global_armed,
            paused=paused,
        )

    return application


app = create_app()
