"""Order Management System (OMS) state machine, idempotency, and per-order locking."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import structlog
from common.leader import LeaderLease
from websockets.exceptions import WebSocketException

from executor.adapters.base import ExtendedBrokerAdapter
from executor.domain import (
    DuplicateClientOrderError,
    ExecutionReport,
    ExecutorError,
    IdempotentReplayError,
    IllegalTransitionError,
    OrderRequest,
    OrderState,
    OrderStatus,
    RiskRejectedError,
    Side,
    SubmitInDoubtError,
    Venue,
)
from executor.locks import KeyedLockMap
from executor.risk import KillSwitchManager, PauseManager, PreTradeRiskEngine

log = structlog.get_logger(__name__)


ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.CREATED: frozenset({OrderStatus.SUBMITTING, OrderStatus.REJECTED}),
    OrderStatus.SUBMITTING: frozenset(
        {
            OrderStatus.NEW,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.EXPIRED,
            OrderStatus.REJECTED,
        }
    ),
    OrderStatus.NEW: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.EXPIRED,
            OrderStatus.REJECTED,
        }
    ),
    OrderStatus.PARTIALLY_FILLED: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.EXPIRED,
        }
    ),
    OrderStatus.FILLED: frozenset(),
    OrderStatus.CANCELED: frozenset(),
    OrderStatus.REJECTED: frozenset(),
    OrderStatus.EXPIRED: frozenset(),
}


class OrderStateMachine:
    """Deterministic OMS state transition rules and Decimal fill aggregation."""

    @staticmethod
    def transition(current: OrderStatus, target: OrderStatus) -> OrderStatus:
        if current.is_terminal:
            if target == current:
                return current
            raise IllegalTransitionError(
                f"Terminal order status {current} cannot transition to {target}"
            )
        if target in ALLOWED_TRANSITIONS[current]:
            return target
        raise IllegalTransitionError(f"Illegal transition {current} -> {target}")

    @staticmethod
    def apply_fill(
        state: OrderState,
        *,
        fill_qty: Decimal,
        fill_price: Decimal,
    ) -> Decimal:
        """Apply an incremental fill using exact Decimal math; returns applied qty."""
        if fill_qty <= Decimal(0):
            return Decimal(0)

        effective_qty = fill_qty
        if state.ordered_qty is not None and state.ordered_qty > Decimal(0):
            remaining_cap = max(Decimal(0), state.ordered_qty - state.filled_qty)
            effective_qty = min(effective_qty, remaining_cap)
            if effective_qty <= Decimal(0):
                return Decimal(0)

        new_filled = state.filled_qty + effective_qty
        if new_filled > Decimal(0):
            total_cost = (state.avg_fill_price * state.filled_qty) + (
                fill_price * effective_qty
            )
            state.avg_fill_price = total_cost / new_filled
        state.filled_qty = new_filled
        if state.ordered_qty is not None and state.ordered_qty > Decimal(0):
            state.remaining_qty = max(Decimal(0), state.ordered_qty - state.filled_qty)
        else:
            state.remaining_qty = Decimal(0)
        return effective_qty


class IdempotencyStore:
    """Combines DB order idempotency with in-memory execution ID deduplication."""

    def __init__(self, order_store: Any, exec_writer: Any) -> None:
        self._order_store = order_store
        self._exec_writer = exec_writer
        self._seen_execs: set[tuple[Venue, str]] = set()

    async def reserve_or_get(self, state: OrderState) -> tuple[bool, OrderState | None]:
        return await self._order_store.reserve_or_get(state)

    async def record_execution_once(
        self,
        order_id: str,
        *,
        venue: Venue,
        broker_exec_id: str,
        price: Decimal,
        qty: Decimal,
        fee: Decimal,
        ts: datetime,
    ) -> bool:
        if broker_exec_id and (venue, broker_exec_id) in self._seen_execs:
            return False
        inserted = await self._exec_writer.record_execution(
            order_id,
            broker_exec_id=broker_exec_id,
            price=price,
            qty=qty,
            fee=fee,
            ts=ts,
        )
        if inserted and broker_exec_id:
            self._seen_execs.add((venue, broker_exec_id))
        return inserted


class OMSEngine:
    """Single-venue Order Management System coordinating intents, fills, and WS lifecycle."""

    def __init__(
        self,
        venue: Venue,
        adapter: ExtendedBrokerAdapter,
        order_store: Any,
        exec_writer: Any,
        risk_engine: PreTradeRiskEngine,
        kill_switch: KillSwitchManager,
        pause_mgr: PauseManager,
        lease: LeaderLease,
        report_pub: Any,
        notify_pub: Any,
        *,
        disconnect_cancel_threshold_sec: float = 30.0,
    ) -> None:
        self.venue = venue
        self.adapter = adapter
        self.order_store = order_store
        self.exec_writer = exec_writer
        self.idempotency = IdempotencyStore(order_store, exec_writer)
        self.risk_engine = risk_engine
        self.kill_switch = kill_switch
        self.pause_mgr = pause_mgr
        self.lease = lease
        self.report_pub = report_pub
        self.notify_pub = notify_pub
        self.disconnect_cancel_threshold_sec = disconnect_cancel_threshold_sec

        self.locks = KeyedLockMap()
        self._open_orders: dict[str, OrderState] = {}
        self._in_flight_submits: int = 0
        self._drained_event = asyncio.Event()
        self._drained_event.set()
        self.ws_connected: bool = False
        self.draining: bool = False

        self.risk_engine.set_oms_hooks(
            reserved_notional_fn=self.open_buy_reserved_notional,
            open_order_count_fn=self.open_orders_count,
        )

    def open_orders_count(self) -> int:
        return sum(1 for o in self._open_orders.values() if not o.status.is_terminal)

    def open_buy_reserved_notional(self) -> Decimal:
        total = Decimal(0)
        for o in self._open_orders.values():
            if o.status.is_terminal or o.side != Side.BUY:
                continue
            if o.remaining_qty > Decimal(0) and o.limit_price is not None:
                total += o.remaining_qty * o.limit_price
            elif o.ordered_qty is not None and o.limit_price is not None:
                rem = max(Decimal(0), o.ordered_qty - o.filled_qty)
                total += rem * o.limit_price
            elif o.ordered_notional is not None:
                total += o.ordered_notional
        return total

    def get_open_orders_snapshot(self) -> list[OrderState]:
        return [o for o in self._open_orders.values() if not o.status.is_terminal]

    async def load_open_orders(self) -> list[OrderState]:
        open_orders = await self.order_store.list_open_orders(venue=self.venue)
        self._open_orders.clear()
        for o in open_orders:
            wire_id = self.adapter.client_ids.to_venue(o.client_order_id)
            o.venue_client_id = wire_id
            self.adapter.client_ids.register_mapping(o.client_order_id, wire_id)
            self._open_orders[o.client_order_id] = o
        return open_orders

    def _begin_in_flight(self) -> None:
        self._in_flight_submits += 1
        self._drained_event.clear()

    def _end_in_flight(self) -> None:
        self._in_flight_submits = max(0, self._in_flight_submits - 1)
        if self._in_flight_submits == 0:
            self._drained_event.set()

    async def wait_in_flight_submits(self, timeout: float = 5.0) -> None:
        if self._in_flight_submits == 0:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._drained_event.wait(), timeout=timeout)

    async def handle_intent(self, req: OrderRequest) -> OrderState:
        if not req.client_order_id.strip():
            raise RiskRejectedError("RISK_INVALID", "empty client_order_id")

        if not self.lease.is_leader:
            raise ExecutorError(
                f"Lease lease:executor:{self.venue.value} not held; refusing intent"
            )

        async with self.locks.hold(req.client_order_id):
            wire_id = self.adapter.client_ids.to_venue(req.client_order_id)
            self.adapter.client_ids.register_mapping(req.client_order_id, wire_id)

            initial_state = OrderState(
                order_id=str(uuid4()),
                client_order_id=req.client_order_id,
                venue_client_id=wire_id,
                broker_order_id=None,
                signal_id=req.signal_id,
                venue=self.venue,
                symbol=req.symbol,
                side=req.side,
                order_type=req.order_type,
                time_in_force=req.time_in_force,
                status=OrderStatus.CREATED,
                ordered_qty=req.quantity,
                ordered_notional=req.notional,
                remaining_qty=req.quantity or Decimal(0),
                limit_price=req.limit_price,
            )
            reserved, existing = await self.idempotency.reserve_or_get(initial_state)
            if not reserved and existing is not None:
                raise IdempotentReplayError(req.client_order_id, existing.status)

            if req.venue != self.venue:
                return await self._reject_order(
                    initial_state,
                    "RISK_VENUE_MISMATCH",
                    f"Order venue={req.venue} != {self.venue}",
                )

            try:
                await self.risk_engine.evaluate(req)
            except RiskRejectedError as exc:
                return await self._reject_order(initial_state, exc.code, exc.detail)

            return await self._submit_reserved_order(initial_state, req)

    async def submit_flatten_bypass_kill(self, req: OrderRequest) -> OrderState:
        """Submit an operator kill-switch reduce-only market flatten order."""
        async with self.locks.hold(req.client_order_id):
            wire_id = self.adapter.client_ids.to_venue(req.client_order_id)
            self.adapter.client_ids.register_mapping(req.client_order_id, wire_id)
            initial_state = OrderState(
                order_id=str(uuid4()),
                client_order_id=req.client_order_id,
                venue_client_id=wire_id,
                broker_order_id=None,
                signal_id=req.signal_id,
                venue=self.venue,
                symbol=req.symbol,
                side=req.side,
                order_type=req.order_type,
                time_in_force=req.time_in_force,
                status=OrderStatus.CREATED,
                ordered_qty=req.quantity,
                ordered_notional=req.notional,
                remaining_qty=req.quantity or Decimal(0),
                limit_price=req.limit_price,
            )
            reserved, existing = await self.idempotency.reserve_or_get(initial_state)
            if not reserved and existing is not None:
                return existing
            return await self._submit_reserved_order(
                initial_state, req, require_leader=False
            )

    async def _submit_reserved_order(
        self,
        state: OrderState,
        req: OrderRequest,
        *,
        require_leader: bool = True,
    ) -> OrderState:
        if require_leader and not self.lease.is_leader:
            raise SubmitInDoubtError("Lost leader lease before SUBMITTING transition")

        state.status = OrderStateMachine.transition(state.status, OrderStatus.SUBMITTING)
        state.updated_at = datetime.now(UTC)
        await self.order_store.update_state(state)
        self._open_orders[req.client_order_id] = state

        self._begin_in_flight()
        try:
            resp = await self.adapter.submit_order(req)
        except DuplicateClientOrderError:
            log.warning("venue_duplicate_client_order_id", client_order_id=req.client_order_id)
            return state
        except SubmitInDoubtError as exc:
            log.error("submit_in_doubt", client_order_id=req.client_order_id, error=str(exc))
            raise
        except RiskRejectedError as exc:
            return await self._reject_order(state, exc.code, exc.detail)
        except Exception as exc:
            log.exception(
                "uncaught_submit_exception_leaving_submitting",
                client_order_id=req.client_order_id,
            )
            raise SubmitInDoubtError(f"Uncaught submit error: {exc}") from exc
        finally:
            self._end_in_flight()

        if not state.status.is_terminal:
            state.broker_order_id = resp.broker_order_id
            state.time_in_force = resp.effective_tif
            if resp.quantized_qty is not None:
                state.ordered_qty = resp.quantized_qty
                state.remaining_qty = max(Decimal(0), resp.quantized_qty - state.filled_qty)
            if resp.quantized_price is not None:
                state.limit_price = resp.quantized_price
            if state.status == OrderStatus.SUBMITTING:
                state.status = OrderStateMachine.transition(state.status, resp.status)
            if state.status.is_terminal:
                self._open_orders.pop(state.client_order_id, None)
            state.updated_at = datetime.now(UTC)
            await self.order_store.update_state(state)
            await self.report_pub.publish_from_state(state)

        return state

    async def _reject_order(self, state: OrderState, code: str, detail: str) -> OrderState:
        state.status = OrderStateMachine.transition(state.status, OrderStatus.REJECTED)
        state.reject_reason = code
        state.updated_at = datetime.now(UTC)
        self._open_orders.pop(state.client_order_id, None)
        await self.order_store.update_state(state)
        await self.report_pub.publish_from_state(state)
        await self.notify_pub.publish_risk_breach(
            venue=self.venue,
            reason=code,
            detail=detail,
            client_order_id=state.client_order_id,
            symbol=state.symbol,
            critical=(code in {"RISK_KILL_SWITCH", "RISK_DAILY_LOSS"}),
        )
        raise RiskRejectedError(code, detail)

    async def mark_submitting_rejected(
        self, client_order_id: str, *, reason: str = "NOT_FOUND_AT_BROKER"
    ) -> OrderState | None:
        async with self.locks.hold(client_order_id):
            state = self._open_orders.get(client_order_id) or await self.order_store.get_by_client_id(
                client_order_id
            )
            if state is None or state.status.is_terminal:
                return state
            if state.status != OrderStatus.SUBMITTING:
                return state
            state.status = OrderStateMachine.transition(state.status, OrderStatus.REJECTED)
            state.reject_reason = reason
            state.updated_at = datetime.now(UTC)
            self._open_orders.pop(client_order_id, None)
            await self.order_store.update_state(state)
            await self.report_pub.publish_from_state(state)
            return state

    async def apply_report(self, report: ExecutionReport) -> OrderState | None:
        """Apply an execution report from private WS or 2s REST poll under KeyedLockMap."""
        async with self.locks.hold(report.client_order_id):
            state = self._open_orders.get(
                report.client_order_id
            ) or await self.order_store.get_by_client_id(report.client_order_id)
            if state is None:
                log.warning(
                    "report_for_unknown_order",
                    venue=self.venue.value,
                    client_order_id=report.client_order_id,
                )
                return None

            if state.status.is_terminal:
                # Idempotent no-op for duplicate terminal report
                if report.status == state.status:
                    return state
                raise IllegalTransitionError(
                    f"Order {state.client_order_id} already terminal ({state.status}), "
                    f"cannot transition to {report.status}"
                )

            if report.broker_order_id and not state.broker_order_id:
                state.broker_order_id = report.broker_order_id

            fill_delta = Decimal(0)
            fill_price = report.last_price if report.last_price > Decimal(0) else report.avg_fill_price
            if report.last_qty > Decimal(0):
                fill_delta = report.last_qty
            elif (
                report.filled_qty > state.filled_qty
                and report.status in {OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED}
            ):
                fill_delta = report.filled_qty - state.filled_qty

            applied_qty = Decimal(0)
            if fill_delta > Decimal(0):
                exec_id = report.exec_id or f"synth:{report.broker_order_id}:{state.filled_qty + fill_delta}"
                inserted = await self.idempotency.record_execution_once(
                    state.order_id,
                    venue=self.venue,
                    broker_exec_id=exec_id,
                    price=fill_price,
                    qty=fill_delta,
                    fee=report.fee,
                    ts=report.timestamp,
                )
                if inserted:
                    applied_qty = OrderStateMachine.apply_fill(
                        state, fill_qty=fill_delta, fill_price=fill_price
                    )

            prev_status = state.status
            target_status = report.status
            # Guard against out-of-order NEW arriving after PARTIALLY_FILLED
            if prev_status == OrderStatus.PARTIALLY_FILLED and target_status == OrderStatus.NEW:
                target_status = OrderStatus.PARTIALLY_FILLED
            elif prev_status == target_status and prev_status in {
                OrderStatus.SUBMITTING,
                OrderStatus.NEW,
            }:
                pass
            else:
                state.status = OrderStateMachine.transition(prev_status, target_status)

            if report.reason and not state.reject_reason and state.status == OrderStatus.REJECTED:
                state.reject_reason = report.reason
            state.updated_at = datetime.now(UTC)

            if state.status.is_terminal:
                self._open_orders.pop(state.client_order_id, None)
            else:
                self._open_orders[state.client_order_id] = state

            if applied_qty > Decimal(0) or state.status != prev_status:
                await self.order_store.update_state(state)
                await self.report_pub.publish_from_state(state, report=report)
                if applied_qty > Decimal(0):
                    await self.notify_pub.publish_fill(
                        venue=self.venue,
                        state=state,
                        last_qty=applied_qty,
                        last_price=fill_price,
                        fee=report.fee,
                    )
            return state

    async def run_private_ws_with_disconnect_guard(
        self,
        *,
        catch_up_fn: Callable[[], Awaitable[None]] | None = None,
        initial_backoff_s: float = 0.5,
    ) -> None:
        """Stream private WS order updates; auto-cancel ONLY on prolonged true disconnect."""
        backoff = initial_backoff_s
        disconnected_since: float | None = None
        disconnect_notified = False

        while not self.draining and self.lease.is_leader and not self.lease.is_handover:
            attempt_started = time.monotonic()
            try:
                async for report in self.adapter.stream_order_updates():
                    if not self.ws_connected:
                        self.ws_connected = True
                        self.risk_engine.broker_ready = True
                        disconnected_since = None
                        disconnect_notified = False
                        backoff = initial_backoff_s
                        if catch_up_fn is not None:
                            await catch_up_fn()
                    await self.apply_report(report)
                # Stream ended cleanly
                if self.draining or self.lease.is_handover or not self.lease.is_leader:
                    return
                raise ConnectionError("Private WS stream closed unexpectedly")
            except asyncio.CancelledError:
                self.ws_connected = False
                raise
            except (
                WebSocketException,
                httpx.HTTPError,
                ExecutorError,
                OSError,
                TimeoutError,
                ValueError,
                RuntimeError,
            ) as exc:
                self.ws_connected = False
                if self.draining or self.lease.is_handover or not self.lease.is_leader:
                    return

                now = time.monotonic()
                # If the socket stayed healthy idle for >= threshold before recycling,
                # this is a fresh disconnect rather than a prolonged outage.
                if (now - attempt_started) >= max(5.0, self.disconnect_cancel_threshold_sec):
                    disconnected_since = None
                    disconnect_notified = False
                    backoff = initial_backoff_s
                    self.risk_engine.broker_ready = True

                if disconnected_since is None:
                    disconnected_since = now
                    if catch_up_fn is not None:
                        with contextlib.suppress(Exception):
                            await catch_up_fn()

                elapsed = now - disconnected_since
                log.warning(
                    "private_ws_disconnected",
                    venue=self.venue.value,
                    elapsed_s=round(elapsed, 2),
                    error=str(exc),
                )
                if (
                    elapsed >= self.disconnect_cancel_threshold_sec
                    and not disconnect_notified
                    and self.lease.is_leader
                    and not self.lease.is_handover
                    and not self.draining
                ):
                    disconnect_notified = True
                    if catch_up_fn is not None:
                        with contextlib.suppress(Exception):
                            await catch_up_fn()
                    try:
                        await asyncio.wait_for(self.adapter.cancel_all_open_orders(), timeout=8.0)
                    except Exception:
                        log.exception("disconnect_auto_cancel_failed", venue=self.venue.value)
                    self.risk_engine.broker_ready = False
                    await self.notify_pub.publish_system(
                        venue=self.venue,
                        severity="WARN",
                        title=f"{self.venue.value} private WS disconnect auto-cancel",
                        body=(
                            f"Private WS disconnected for {elapsed:.1f}s while holding lease; "
                            "open orders canceled."
                        ),
                        reason="PRIVATE_WS_DISCONNECT_AUTO_CANCEL",
                    )

                await asyncio.sleep(backoff)
                backoff = min(10.0, backoff * 2.0)
