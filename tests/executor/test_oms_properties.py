"""Hypothesis property tests, KeyedLockMap concurrency, and OMS idempotency tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import fakeredis.aioredis
import pytest
from conftest import (
    InMemoryExecutionWriter,
    InMemoryOrderStore,
    InMemoryPriceRepository,
    make_order_request,
    make_settings,
)
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from common.leader import LeaderLease
from executor.adapters.fake import FakeBrokerAdapter
from executor.bus_workers import EgressPublishers
from executor.domain import (
    ExecutionReport,
    IdempotentReplayError,
    IllegalTransitionError,
    OrderState,
    OrderStatus,
    OrderType,
    Side,
    TimeInForce,
    Venue,
)
from executor.locks import KeyedLockMap
from executor.oms import OMSEngine, OrderStateMachine
from executor.risk import KillSwitchManager, PauseManager, PreTradeRiskEngine


class OMSStateMachineModel(RuleBasedStateMachine):
    """Property-based state machine testing OrderStateMachine + Decimal fill aggregation."""

    def __init__(self) -> None:
        super().__init__()
        self.state = OrderState(
            order_id=str(uuid4()),
            client_order_id=str(uuid4()),
            venue_client_id="wire-1",
            broker_order_id="brk-1",
            signal_id=None,
            venue=Venue.OKX_DEMO,
            symbol="BTC/USDT",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            time_in_force=TimeInForce.GTC,
            status=OrderStatus.CREATED,
            ordered_qty=Decimal("10.0"),
            ordered_notional=None,
            remaining_qty=Decimal("10.0"),
            limit_price=Decimal(50000),
        )
        self.seen_execs: set[str] = set()
        self.terminal_reached: OrderStatus | None = None
        self.prev_filled = Decimal(0)

    @initialize()
    def start(self) -> None:
        self.state.status = OrderStateMachine.transition(self.state.status, OrderStatus.SUBMITTING)

    @rule()
    def broker_ack(self) -> None:
        if self.state.status == OrderStatus.SUBMITTING:
            self.state.status = OrderStateMachine.transition(self.state.status, OrderStatus.NEW)

    @rule(
        exec_id=st.sampled_from(["e1", "e2", "e3", "e4", "e5"]),
        qty=st.decimals(min_value="0.1", max_value="4.0", places=2),
        price=st.decimals(min_value="10000", max_value="80000", places=2),
    )
    def partial_or_full_fill(self, exec_id: str, qty: Decimal, price: Decimal) -> None:
        if self.state.status.is_terminal:
            # Terminal states reject non-matching transitions and remain immutable
            assert OrderStateMachine.transition(self.state.status, self.state.status) == self.state.status
            return
        if exec_id in self.seen_execs:
            return
        self.seen_execs.add(exec_id)
        OrderStateMachine.apply_fill(self.state, fill_qty=qty, fill_price=price)
        target = (
            OrderStatus.FILLED
            if self.state.filled_qty >= (self.state.ordered_qty or Decimal(0))
            else OrderStatus.PARTIALLY_FILLED
        )
        self.state.status = OrderStateMachine.transition(self.state.status, target)
        if self.state.status.is_terminal:
            self.terminal_reached = self.state.status

    @rule(terminal=st.sampled_from([OrderStatus.CANCELED, OrderStatus.EXPIRED, OrderStatus.REJECTED]))
    def terminal_event(self, terminal: OrderStatus) -> None:
        if self.state.status.is_terminal:
            assert OrderStateMachine.transition(self.state.status, self.state.status) == self.state.status
            if terminal != self.state.status:
                with pytest.raises(IllegalTransitionError):
                    OrderStateMachine.transition(self.state.status, terminal)
            return
        if self.state.status == OrderStatus.PARTIALLY_FILLED and terminal == OrderStatus.REJECTED:
            with pytest.raises(IllegalTransitionError):
                OrderStateMachine.transition(self.state.status, terminal)
            return
        self.state.status = OrderStateMachine.transition(self.state.status, terminal)
        self.terminal_reached = terminal

    @invariant()
    def assert_oms_invariants(self) -> None:
        assert self.state.filled_qty >= self.prev_filled
        self.prev_filled = self.state.filled_qty
        assert self.state.ordered_qty is not None
        assert self.state.filled_qty <= self.state.ordered_qty
        assert self.state.remaining_qty == self.state.ordered_qty - self.state.filled_qty
        if self.terminal_reached is not None:
            assert self.state.status == self.terminal_reached


TestOMSHypothesis = OMSStateMachineModel.TestCase
TestOMSHypothesis.settings = hyp_settings(max_examples=50, stateful_step_count=20)


async def test_keyed_lock_map_serializes_same_key_and_evicts() -> None:
    locks = KeyedLockMap()
    trace: list[str] = []

    async def worker(name: str, key: str, delay: float) -> None:
        async with locks.hold(key):
            trace.append(f"enter:{name}")
            await asyncio.sleep(delay)
            trace.append(f"exit:{name}")

    await asyncio.gather(
        worker("w1", "ord-A", 0.02),
        worker("w2", "ord-A", 0.01),
    )
    assert trace in (
        ["enter:w1", "exit:w1", "enter:w2", "exit:w2"],
        ["enter:w2", "exit:w2", "enter:w1", "exit:w1"],
    )
    assert locks.active_count() == 0


async def test_oms_idempotency_and_duplicate_exec_dedup() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    settings = make_settings(Venue.OKX_DEMO)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USDT", "OKX", Decimal(50000))
    order_store = InMemoryOrderStore(Venue.OKX_DEMO)
    exec_writer = InMemoryExecutionWriter(Venue.OKX_DEMO, order_store)
    adapter = FakeBrokerAdapter(Venue.OKX_DEMO)
    ks = KillSwitchManager(redis, venue=Venue.OKX_DEMO)
    pause_mgr = PauseManager(redis)
    egress = EgressPublishers(redis)
    lease = LeaderLease(redis, lease_key="lease:executor:okx_demo", ttl_ms=5000)
    assert await lease.acquire()

    risk = PreTradeRiskEngine(
        settings=settings,
        venue=Venue.OKX_DEMO,
        adapter=adapter,
        price_repo=price_repo,
        order_store=order_store,
        kill_switch=ks,
        pause_mgr=pause_mgr,
        notify_pub=egress.notifications,
    )
    oms = OMSEngine(
        venue=Venue.OKX_DEMO,
        adapter=adapter,
        order_store=order_store,
        exec_writer=exec_writer,
        risk_engine=risk,
        kill_switch=ks,
        pause_mgr=pause_mgr,
        lease=lease,
        report_pub=egress.reports,
        notify_pub=egress.notifications,
    )

    req = make_order_request(
        venue=Venue.OKX_DEMO,
        symbol="BTC/USDT",
        quantity=Decimal("0.05"),
        limit_price=Decimal(50000),
    )
    state = await oms.handle_intent(req)
    assert state.status == OrderStatus.NEW

    # Replaying identical client_order_id raises IdempotentReplayError with zero duplicate submit
    with pytest.raises(IdempotentReplayError):
        await oms.handle_intent(req)
    assert len(adapter.submitted_requests) == 1

    # Concurrent duplicate execution reports with identical exec_id apply fill exactly once
    rep = ExecutionReport(
        event_id=str(uuid4()),
        exec_id="exec-dup-1",
        client_order_id=req.client_order_id,
        broker_order_id=state.broker_order_id or "",
        venue=Venue.OKX_DEMO,
        symbol="BTC/USDT",
        side=Side.BUY,
        status=OrderStatus.PARTIALLY_FILLED,
        event="partial_fill",
        last_qty=Decimal("0.02"),
        last_price=Decimal(49900),
        filled_qty=Decimal("0.02"),
        remaining_qty=Decimal("0.03"),
        avg_fill_price=Decimal(49900),
        fee=Decimal("0.05"),
        timestamp=datetime.now(UTC),
    )
    await asyncio.gather(oms.apply_report(rep), oms.apply_report(rep))
    updated = await order_store.get_by_client_id(req.client_order_id)
    assert updated is not None
    assert updated.filled_qty == Decimal("0.02")
    assert updated.remaining_qty == Decimal("0.03")
    assert updated.avg_fill_price == Decimal(49900)
    assert len(exec_writer.rows) == 1


async def test_bus_workers_order_request_and_emergency_kill_and_poller_reconciler(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    from conftest import InMemoryHeartbeatWriter, InMemorySnapshotWriter

    from common.bus import publish_envelope
    from common.contracts import (
        CommandTarget,
        EmergencyCommand,
        EmergencyCommandEvent,
        OrderRequestEvent,
    )
    from common.contracts import (
        OrderType as ContractOrderType,
    )
    from common.contracts import (
        RiskParameters as ContractRiskParameters,
    )
    from common.contracts import (
        Side as ContractSide,
    )
    from executor.bus_workers import EmergencyControlConsumer, OrderRequestConsumer
    from executor.reconcile import OrderPoller, Reconciler, calculate_realized_and_mtm_equity

    # Pure CEX MTM equity helper check
    eq, cash, bp = calculate_realized_and_mtm_equity(
        venue=Venue.BINANCE_TESTNET,
        quote_free=Decimal(1000),
        quote_locked=Decimal(200),
        base_balances={"BTC": (Decimal("0.5"), Decimal(0))},
        mark_prices={"BTC/USDT": Decimal(60000)},
    )
    assert cash == Decimal(1200)
    assert bp == Decimal(1000)
    assert eq == Decimal(31200)

    settings = make_settings(Venue.OKX_DEMO)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USDT", "OKX", Decimal(60000))
    order_store = InMemoryOrderStore(Venue.OKX_DEMO)
    exec_writer = InMemoryExecutionWriter(Venue.OKX_DEMO, order_store)
    snap_writer = InMemorySnapshotWriter(order_store)
    hb_writer = InMemoryHeartbeatWriter()
    adapter = FakeBrokerAdapter(Venue.OKX_DEMO, cash=Decimal(10000))
    ks = KillSwitchManager(fake_redis, venue=Venue.OKX_DEMO)
    pm = PauseManager(fake_redis)
    egress = EgressPublishers(fake_redis)
    lease = LeaderLease(fake_redis, lease_key="lease:executor:okx_demo", ttl_ms=5000)
    assert await lease.acquire()

    risk = PreTradeRiskEngine(
        settings=settings,
        venue=Venue.OKX_DEMO,
        adapter=adapter,
        price_repo=price_repo,
        order_store=order_store,
        kill_switch=ks,
        pause_mgr=pm,
        notify_pub=egress.notifications,
    )
    oms = OMSEngine(
        venue=Venue.OKX_DEMO,
        adapter=adapter,
        order_store=order_store,
        exec_writer=exec_writer,
        risk_engine=risk,
        kill_switch=ks,
        pause_mgr=pm,
        lease=lease,
        report_pub=egress.reports,
        notify_pub=egress.notifications,
    )

    req_consumer = OrderRequestConsumer(
        redis=fake_redis,
        venue=Venue.OKX_DEMO,
        oms=oms,
        consumer_name="test-1",
        block_ms=10,
    )
    await req_consumer.ensure_group()

    clid = str(uuid4())
    await publish_envelope(
        fake_redis,
        "orders.requests.okx_demo",
        OrderRequestEvent(
            event_id=str(uuid4()),
            client_order_id=clid,
            signal_id=str(uuid4()),
            symbol="BTC/USDT",
            action=ContractSide.BUY,
            order_type=ContractOrderType.LIMIT,
            quantity=Decimal("0.05"),
            limit_price=Decimal(60000),
            timestamp_ms=1700000000000,
            risk_parameters=ContractRiskParameters(
                max_notional=Decimal(5000), max_deviation_bps=150
            ),
            venue="okx_demo",
        ),
    )
    assert await req_consumer.process_once() == 1
    assert await fake_redis.xlen("orders.reports") >= 1

    # Poller catches remote fill + Reconciler writes snapshot & heartbeat
    poller = OrderPoller(oms=oms, adapter=adapter, interval_ms=50)
    remote_ord = adapter.orders_by_client_id[clid]
    remote_ord.status = OrderStatus.FILLED
    remote_ord.filled_qty = Decimal("0.05")
    remote_ord.remaining_qty = Decimal(0)
    remote_ord.avg_fill_price = Decimal(60000)
    assert await poller.catch_up_once() == 1
    stored = await order_store.get_by_client_id(clid)
    assert stored is not None
    assert stored.status == OrderStatus.FILLED

    reconciler = Reconciler(
        oms=oms,
        adapter=adapter,
        order_store=order_store,
        snapshot_writer=snap_writer,
        heartbeat_writer=hb_writer,
    )
    await reconciler.reconcile_once()
    assert len(order_store.snapshots) == 1
    assert hb_writer.heartbeats["executor-okx_demo"]["status"] == "online"

    # EmergencyControlConsumer handles global KILL without flattening
    emerg = EmergencyControlConsumer(
        redis=fake_redis,
        venue=Venue.OKX_DEMO,
        kill_switch=ks,
        pause_mgr=pm,
        adapter=adapter,
        notify_pub=egress.notifications,
        consumer_name="test-1",
        block_ms=10,
    )
    await emerg.ensure_group()
    await publish_envelope(
        fake_redis,
        "control.emergency",
        EmergencyCommandEvent(
            event_id=str(uuid4()),
            timestamp_ms=1700000001000,
            command=EmergencyCommand.KILL,
            target=CommandTarget.BOTH,
            requested_by_user_id="op-1",
            chat_id="chat-1",
            venue="",
        ),
    )
    assert await emerg.process_once() == 1
    assert await fake_redis.get("risk:kill_switch") == "1"
    assert await fake_redis.get("risk:kill_switch:okx_demo") == "1"
