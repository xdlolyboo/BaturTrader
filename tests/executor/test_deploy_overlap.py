"""Rolling deploy overlap, leader lease handover vs true disconnect auto-cancel tests."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from uuid import uuid4

import fakeredis.aioredis
from conftest import (
    InMemoryExecutionWriter,
    InMemoryHeartbeatWriter,
    InMemoryOrderStore,
    InMemoryPriceRepository,
    InMemorySnapshotWriter,
    make_order_request,
    make_settings,
)
from fastapi.testclient import TestClient

from common.leader import LeaderLease
from executor.adapters.fake import FakeBrokerAdapter
from executor.domain import OrderState, OrderStatus, OrderType, Side, TimeInForce, Venue
from executor.main import ExecutorRuntime, bind_runtime_to_app, create_app


async def test_deploy_overlap_handover_preserves_open_orders_and_adopts_without_duplicates(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """§6.5 & §6.6 rolling deploy simulation across two concurrent executor replicas."""
    venue = Venue.OKX_DEMO
    shared_orders: dict[str, OrderState] = {}
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USDT", "OKX", Decimal(60000))

    # Seed 2 open limit orders in DB + broker
    open_ids = [str(uuid4()), str(uuid4())]
    ad_old = FakeBrokerAdapter(venue)
    ad_new = FakeBrokerAdapter(venue)
    for idx, cid in enumerate(open_ids):
        st = OrderState(
            order_id=str(uuid4()),
            client_order_id=cid,
            venue_client_id=ad_old.client_ids.to_venue(cid),
            broker_order_id=f"brk-open-{idx}",
            signal_id=None,
            venue=venue,
            symbol="BTC/USDT",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            time_in_force=TimeInForce.GTC,
            status=OrderStatus.NEW,
            ordered_qty=Decimal("0.05"),
            ordered_notional=None,
            remaining_qty=Decimal("0.05"),
            limit_price=Decimal(59000),
        )
        shared_orders[cid] = st
        ad_old.orders_by_client_id[cid] = st
        ad_new.orders_by_client_id[cid] = st

    settings = make_settings(
        venue,
        LEADER_LEASE_TTL_MS=3000,
        EXECUTOR_DRAIN_TIMEOUT_S=2.0,
        EXECUTOR_CANCEL_ON_START=False,
    )

    store_old = InMemoryOrderStore(venue, shared_orders=shared_orders)
    rt_old = ExecutorRuntime(
        settings=settings,
        redis=fake_redis,
        order_store=store_old,
        exec_writer=InMemoryExecutionWriter(venue, store_old),
        price_repo=price_repo,
        snapshot_writer=InMemorySnapshotWriter(store_old),
        heartbeat_writer=InMemoryHeartbeatWriter(),
        adapter=ad_old,
        lease=LeaderLease(fake_redis, lease_key=f"lease:executor:{venue.value}", ttl_ms=3000, instance_id="old-1"),
    )
    await rt_old.start()
    # Wait for old replica to acquire lease
    for _ in range(50):
        if rt_old.lease.is_leader and ad_old.connect_calls >= 1:
            break
        await asyncio.sleep(0.02)
    assert rt_old.lease.is_leader is True
    assert len(rt_old.oms.get_open_orders_snapshot()) == 2

    # Boot new replica while old replica holds the lease
    store_new = InMemoryOrderStore(venue, shared_orders=shared_orders)
    rt_new = ExecutorRuntime(
        settings=settings,
        redis=fake_redis,
        order_store=store_new,
        exec_writer=InMemoryExecutionWriter(venue, store_new),
        price_repo=price_repo,
        snapshot_writer=InMemorySnapshotWriter(store_new),
        heartbeat_writer=InMemoryHeartbeatWriter(),
        adapter=ad_new,
        lease=LeaderLease(fake_redis, lease_key=f"lease:executor:{venue.value}", ttl_ms=3000, instance_id="new-2"),
    )
    app_new = create_app(use_lifespan=False)
    bind_runtime_to_app(app_new, rt_new)
    await rt_new.start()
    await asyncio.sleep(0.05)

    # Standby replica: /healthz is 200 OK, /readyz reports is_leader=False, zero broker I/O
    client_new = TestClient(app_new)
    assert client_new.get("/healthz").status_code == 200
    assert client_new.get("/readyz").json()["is_leader"] is False
    assert rt_new.lease.is_leader is False
    assert ad_new.connect_calls == 0
    assert ad_new.poll_calls == 0
    assert ad_new.ws_connect_calls == 0

    # Simulate an in-flight submit_order on replica_old during SIGTERM shutdown
    submit_started = asyncio.Event()
    allow_submit_finish = asyncio.Event()
    orig_submit = ad_old.submit_order

    async def delayed_submit(order: object) -> object:
        submit_started.set()
        await allow_submit_finish.wait()
        resp = await orig_submit(order)  # type: ignore[arg-type]
        # Mirror venue visibility into new replica's view of venue state
        ad_new.orders_by_client_id[order.client_order_id] = ad_old.orders_by_client_id[  # type: ignore[attr-defined]
            order.client_order_id
        ]
        return resp

    ad_old.submit_order = delayed_submit  # type: ignore[method-assign]
    inflight_req = make_order_request(
        venue=venue, symbol="BTC/USDT", quantity=Decimal("0.02"), limit_price=Decimal(59500)
    )
    submit_task = asyncio.create_task(rt_old.oms.handle_intent(inflight_req))
    await asyncio.wait_for(submit_started.wait(), timeout=1.0)

    # Trigger graceful SIGTERM handover while submit is in flight
    shutdown_task = asyncio.create_task(rt_old.shutdown())
    await asyncio.sleep(0.05)
    assert not shutdown_task.done()  # Still draining in-flight submit!

    allow_submit_finish.set()
    submitted_state = await submit_task
    assert submitted_state.status == OrderStatus.NEW
    await shutdown_task

    # CRITICAL INVARIANT: Handover MUST NOT call cancel_all_open_orders()
    assert ad_old.cancel_all_calls == 0
    assert rt_old.lease.is_handover is True

    # New replica acquires lease and adopts all 3 open orders without re-submitting
    for _ in range(100):
        if rt_new.lease.is_leader and ad_new.connect_calls >= 1:
            break
        await asyncio.sleep(0.02)
    assert rt_new.lease.is_leader is True
    adopted_ids = {o.client_order_id for o in rt_new.oms.get_open_orders_snapshot()}
    assert set(open_ids).issubset(adopted_ids)
    assert inflight_req.client_order_id in adopted_ids
    assert len(ad_new.submitted_requests) == 0

    await rt_new.shutdown()


async def test_true_private_ws_disconnect_auto_cancels_after_threshold(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Path B: Unexpected private WS outage >= threshold while holding lease triggers auto-cancel."""
    venue = Venue.OKX_DEMO
    settings = make_settings(venue, DISCONNECT_CANCEL_THRESHOLD_SEC=0.05)
    order_store = InMemoryOrderStore(venue)
    price_repo = InMemoryPriceRepository()
    adapter = FakeBrokerAdapter(venue)
    # Build runtime without starting background lease loops so only one WS guard runs
    rt = ExecutorRuntime(
        settings=settings,
        redis=fake_redis,
        order_store=order_store,
        exec_writer=InMemoryExecutionWriter(venue, order_store),
        price_repo=price_repo,
        snapshot_writer=InMemorySnapshotWriter(order_store),
        heartbeat_writer=InMemoryHeartbeatWriter(),
        adapter=adapter,
    )
    rt.lease._on_acquire_cbs.clear()
    assert await rt.lease.acquire()
    assert rt.lease.is_handover is False

    # Push repeated WS failures into adapter.ws_queue
    await adapter.ws_queue.put(ConnectionError("socket reset"))
    await adapter.ws_queue.put(ConnectionError("socket still down"))
    await adapter.ws_queue.put(ConnectionError("socket down again"))

    ws_task = asyncio.create_task(
        rt.oms.run_private_ws_with_disconnect_guard(initial_backoff_s=0.03)
    )
    for _ in range(50):
        if adapter.cancel_all_calls >= 1:
            break
        await asyncio.sleep(0.02)

    assert adapter.cancel_all_calls >= 1
    assert rt.risk_engine.broker_ready is False
    ws_task.cancel()
    await asyncio.gather(ws_task, return_exceptions=True)
