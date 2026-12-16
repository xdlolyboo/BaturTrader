"""Always-on 2s REST OrderPoller and 15s Reconciler (MTM equity, snapshots, drift)."""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

import structlog

from executor.adapters.base import ExtendedBrokerAdapter
from executor.domain import (
    AccountSummary,
    DriftUnrecoverableError,
    ExecutionReport,
    OrderState,
    OrderStatus,
    Venue,
)
from executor.oms import OMSEngine

log = structlog.get_logger(__name__)


def _status_to_event(
    status: OrderStatus,
) -> Literal["new", "partial_fill", "fill", "canceled", "expired", "rejected"]:
    return {
        OrderStatus.NEW: "new",
        OrderStatus.PARTIALLY_FILLED: "partial_fill",
        OrderStatus.FILLED: "fill",
        OrderStatus.CANCELED: "canceled",
        OrderStatus.EXPIRED: "expired",
        OrderStatus.REJECTED: "rejected",
    }.get(status, "new")  # type: ignore[return-value]


class OrderPoller:
    """2s REST fallback poll catching missed WS frames and resolving SUBMITTING orders."""

    def __init__(
        self,
        *,
        oms: OMSEngine,
        adapter: ExtendedBrokerAdapter,
        interval_ms: int = 2000,
        submitting_timeout_s: float = 10.0,
    ) -> None:
        self.oms = oms
        self.adapter = adapter
        self.interval_s = max(0.05, interval_ms / 1000.0)
        self.submitting_timeout_s = submitting_timeout_s

    async def catch_up_once(self) -> int:
        """Poll every non-terminal local order against the broker REST API."""
        open_orders = self.oms.get_open_orders_snapshot()
        if not open_orders:
            open_orders = await self.oms.load_open_orders()

        updated = 0
        now = datetime.now(UTC)
        for local in open_orders:
            if local.status.is_terminal:
                continue
            remote = await self.adapter.get_order_status(
                local.client_order_id, symbol=local.symbol
            )
            if remote is None:
                if local.status == OrderStatus.SUBMITTING:
                    created = local.created_at
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=UTC)
                    if (now - created).total_seconds() >= self.submitting_timeout_s:
                        await self.oms.mark_submitting_rejected(
                            local.client_order_id, reason="NOT_FOUND_AT_BROKER"
                        )
                        updated += 1
                continue

            if local.status == OrderStatus.FILLED and remote.status in {
                OrderStatus.NEW,
                OrderStatus.PARTIALLY_FILLED,
            }:
                await self.oms.notify_pub.publish_system(
                    venue=self.oms.venue,
                    severity="CRITICAL",
                    title=f"{self.oms.venue.value} unrecoverable order drift",
                    body=(
                        f"Order {local.client_order_id} is locally FILLED "
                        f"but remotely {remote.status}"
                    ),
                    reason="DRIFT_UNRECOVERABLE",
                )
                raise DriftUnrecoverableError(
                    f"Local FILLED vs remote {remote.status} for {local.client_order_id}"
                )

            if remote.status != local.status or remote.filled_qty > local.filled_qty:
                delta = max(Decimal(0), remote.filled_qty - local.filled_qty)
                report = ExecutionReport(
                    event_id=f"poll:{local.client_order_id}:{remote.status}:{remote.filled_qty}",
                    exec_id=f"poll:{remote.broker_order_id or local.client_order_id}:{remote.filled_qty}",
                    client_order_id=local.client_order_id,
                    broker_order_id=remote.broker_order_id or local.broker_order_id or "",
                    venue=self.oms.venue,
                    symbol=local.symbol,
                    side=local.side,
                    status=remote.status,
                    event=_status_to_event(remote.status),
                    last_qty=delta,
                    last_price=remote.avg_fill_price,
                    filled_qty=remote.filled_qty,
                    remaining_qty=remote.remaining_qty,
                    avg_fill_price=remote.avg_fill_price,
                    fee=Decimal(0),
                    timestamp=now,
                    reason=remote.reject_reason or "",
                )
                await self.oms.apply_report(report)
                updated += 1
        return updated

    async def run_forever(self) -> None:
        while not self.oms.draining and self.oms.lease.is_leader:
            await self.catch_up_once()
            await asyncio.sleep(self.interval_s)


class Reconciler:
    """15s full account, position, snapshot, heartbeat, and equity-drift reconciler."""

    def __init__(
        self,
        *,
        oms: OMSEngine,
        adapter: ExtendedBrokerAdapter,
        order_store: Any,
        snapshot_writer: Any | None = None,
        heartbeat_writer: Any | None = None,
        service_name: str = "",
        interval_s: float = 15.0,
        pnl_notify_interval_s: float = 3600.0,
        drift_threshold: Decimal = Decimal("0.05"),
    ) -> None:
        self.oms = oms
        self.adapter = adapter
        self.order_store = order_store
        self.snapshot_writer = snapshot_writer
        self.heartbeat_writer = heartbeat_writer
        self.service_name = service_name or f"executor-{oms.venue.value}"
        self.interval_s = interval_s
        self.pnl_notify_interval_s = pnl_notify_interval_s
        self.drift_threshold = drift_threshold
        self._last_pnl_notify_ts: float = 0.0
        self.expected_equity: Decimal | None = None

    async def reconcile_once(self) -> AccountSummary:
        account = await self.adapter.get_account()
        await self.adapter.get_positions()
        if not self.oms.risk_engine.broker_ready:
            self.oms.risk_engine.broker_ready = True

        if self.expected_equity is not None and account.equity > Decimal(0):
            drift_ratio = abs(self.expected_equity - account.equity) / account.equity
            if drift_ratio > self.drift_threshold:
                log.critical(
                    "equity_drift_exceeded",
                    venue=self.oms.venue.value,
                    expected=str(self.expected_equity),
                    remote=str(account.equity),
                    drift_ratio=str(drift_ratio),
                )
                await self.oms.kill_switch.arm_venue(reason="EQUITY_DRIFT_5PCT")
                with contextlib.suppress(Exception):
                    await self.adapter.cancel_all_open_orders()
                await self.oms.notify_pub.publish_system(
                    venue=self.oms.venue,
                    severity="CRITICAL",
                    title=f"{self.oms.venue.value} equity drift > 5%",
                    body=(
                        f"Expected {self.expected_equity:,.2f} vs exchange {account.equity:,.2f} "
                        f"{account.quote_currency} (drift {drift_ratio * 100:.2f}%)"
                    ),
                    reason="EQUITY_DRIFT_5PCT",
                )

        if self.snapshot_writer is not None:
            await self.snapshot_writer.write_snapshot(account, self.adapter.candle_source)

        if self.heartbeat_writer is not None:
            venue_armed, global_armed = await self.oms.kill_switch.get_states()
            paused = await self.oms.pause_mgr.is_paused()
            if venue_armed or global_armed:
                hb_status = "killed"
            elif paused:
                hb_status = "paused"
            elif self.oms.lease.is_leader:
                hb_status = "online"
            else:
                hb_status = "standby"
            await self.heartbeat_writer.upsert_heartbeat(
                service_name=self.service_name,
                venue=self.oms.venue,
                status=hb_status,
                ws_connected=(
                    self.oms.ws_connected or bool(getattr(self.adapter, "ws_connected", False))
                ),
            )

        now_mono = time.monotonic()
        if (now_mono - self._last_pnl_notify_ts) >= self.pnl_notify_interval_s:
            self._last_pnl_notify_ts = now_mono
            await self.oms.notify_pub.publish_daily_pnl(account)

        return account

    async def run_forever(self) -> None:
        while not self.oms.draining and self.oms.lease.is_leader:
            await self.reconcile_once()
            await asyncio.sleep(self.interval_s)


def calculate_realized_and_mtm_equity(
    *,
    venue: Venue,
    quote_free: Decimal,
    quote_locked: Decimal,
    base_balances: dict[str, tuple[Decimal, Decimal]],
    mark_prices: dict[str, Decimal],
) -> tuple[Decimal, Decimal, Decimal]:
    """Pure Decimal helper returning (equity, cash, buying_power) for a CEX spot book."""
    cash = quote_free + quote_locked
    buying_power = quote_free
    quote = venue.quote_currency
    non_quote_mv = Decimal(0)
    for asset, (avail, locked) in base_balances.items():
        if asset == quote:
            continue
        qty = avail + locked
        if qty <= Decimal(0):
            continue
        sym = f"{asset}/{quote}"
        px = mark_prices.get(sym, Decimal(0))
        non_quote_mv += qty * px
    return cash + non_quote_mv, cash, buying_power


__all__ = [
    "OrderPoller",
    "OrderState",
    "Reconciler",
    "calculate_realized_and_mtm_equity",
]
