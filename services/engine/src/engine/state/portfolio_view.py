"""Isolated per-venue Decimal portfolio and pending-order state."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import asyncpg
import structlog

from common.contracts import ExecutionReportEvent, OrderRequestEvent
from engine.domain.enums import VenueId

log = structlog.get_logger(__name__)

ZERO = Decimal(0)
TERMINAL_STATUSES = frozenset({"FILLED", "CANCELED", "REJECTED", "EXPIRED"})
ACTIVE_STATUSES = frozenset({"CREATED", "SUBMITTING", "NEW", "PARTIALLY_FILLED"})


def _to_dec(raw: str | Decimal | float | None, default: Decimal = ZERO) -> Decimal:
    if raw is None or str(raw).strip() == "":
        return default
    return raw if isinstance(raw, Decimal) else Decimal(str(raw))


def _enum_token(val: Any, prefix: str) -> str:
    raw = val.name if hasattr(val, "name") else str(val)
    return raw.strip().upper().removeprefix(prefix)


@dataclass
class SymbolPosition:
    symbol: str
    qty: Decimal = ZERO
    avg_entry_price: Decimal = ZERO
    cost_basis: Decimal = ZERO
    realized_pnl: Decimal = ZERO
    updated_at_ms: int = 0


@dataclass
class PendingOrderLock:
    client_order_id: str
    symbol: str
    action: str
    requested_notional: Decimal = ZERO
    ordered_qty: Decimal = ZERO
    cumulative_filled_qty: Decimal = ZERO
    status: str = "CREATED"
    updated_at_ms: int = 0


@dataclass
class PortfolioView:
    """Isolated per-venue position and open-order tracker. Never shared across venues."""

    venue: VenueId
    positions: dict[str, SymbolPosition] = field(default_factory=dict)
    pending_orders: dict[str, PendingOrderLock] = field(default_factory=dict)
    buying_power_cap: Decimal | None = None
    seen_exec_ids: set[str] = field(default_factory=set)
    _seen_exec_order: deque[str] = field(default_factory=lambda: deque(maxlen=10_000))

    def _remember_exec_id(self, exec_id: str) -> None:
        if exec_id in self.seen_exec_ids:
            return
        if len(self._seen_exec_order) == self._seen_exec_order.maxlen:
            evicted = self._seen_exec_order.popleft()
            self.seen_exec_ids.discard(evicted)
        self._seen_exec_order.append(exec_id)
        self.seen_exec_ids.add(exec_id)

    def long_qty(self, symbol: str) -> Decimal:
        """Return settled long quantity for symbol on THIS venue only."""
        pos = self.positions.get(symbol)
        if pos is None or pos.qty <= ZERO:
            return ZERO
        return pos.qty

    def has_long(self, symbol: str) -> bool:
        """True iff THIS venue holds a positive long position and has no active SELL lock."""
        if self.long_qty(symbol) <= ZERO:
            return False
        return not any(
            lock.symbol == symbol and lock.action == "SELL" and lock.status in ACTIVE_STATUSES
            for lock in self.pending_orders.values()
        )

    def has_pending_buy(self, symbol: str) -> bool:
        """True iff THIS venue already has an active in-flight BUY order for symbol."""
        return any(
            lock.symbol == symbol and lock.action == "BUY" and lock.status in ACTIVE_STATUSES
            for lock in self.pending_orders.values()
        )

    def register_outbound_intent(self, order: OrderRequestEvent) -> None:
        """Record an outbound OrderRequestEvent on THIS venue before/after XADD."""
        if order.venue != self.venue.value:
            raise ValueError(
                f"Cross-venue order registration forbidden: {order.venue} != {self.venue.value}"
            )
        action_str = _enum_token(order.action, "SIDE_")
        self.pending_orders[order.client_order_id] = PendingOrderLock(
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            action=action_str,
            requested_notional=_to_dec(order.notional),
            ordered_qty=_to_dec(order.quantity),
            cumulative_filled_qty=ZERO,
            status="SUBMITTING",
            updated_at_ms=int(order.timestamp_ms),
        )

    def apply_report(self, report: ExecutionReportEvent) -> None:
        """Apply an ExecutionReportEvent for THIS venue.
        Correctly handles notional-only market buys where ordered_qty is 0/unknown until fill.
        """
        if report.venue and report.venue != self.venue.value:
            raise ValueError(
                f"Cross-venue report application forbidden: {report.venue} != {self.venue.value}"
            )

        if report.exec_id and report.exec_id in self.seen_exec_ids:
            return

        status_str = _enum_token(report.status, "ORDER_STATUS_")
        cid = report.client_order_id
        lock = self.pending_orders.get(cid)

        raw_side = (
            lock.action
            if lock is not None
            else getattr(report, "side", None) or getattr(report, "action", "BUY")
        )
        side = _enum_token(raw_side, "SIDE_")

        cum_filled = _to_dec(report.filled_qty)
        last_qty = _to_dec(report.last_fill_qty)
        fill_price = _to_dec(report.last_fill_price) or _to_dec(report.avg_fill_price)

        prev_cum = lock.cumulative_filled_qty if lock is not None else ZERO
        if cum_filled > prev_cum:
            delta_qty = cum_filled - prev_cum
        elif last_qty > ZERO and status_str in ("PARTIALLY_FILLED", "FILLED") and prev_cum == ZERO:
            delta_qty = last_qty
            cum_filled = last_qty
        else:
            delta_qty = ZERO

        if delta_qty > ZERO:
            if report.exec_id:
                self._remember_exec_id(report.exec_id)
            pos = self.positions.get(report.symbol)
            if pos is None:
                pos = SymbolPosition(symbol=report.symbol)
                self.positions[report.symbol] = pos

            if side == "BUY":
                added_cost = delta_qty * fill_price
                new_qty = pos.qty + delta_qty
                pos.cost_basis += added_cost
                pos.avg_entry_price = (pos.cost_basis / new_qty) if new_qty > ZERO else ZERO
                pos.qty = new_qty
                if self.buying_power_cap is not None and added_cost > ZERO:
                    self.buying_power_cap = max(ZERO, self.buying_power_cap - added_cost)
            elif side == "SELL":
                sell_qty = min(pos.qty, delta_qty)
                if fill_price > ZERO and pos.avg_entry_price > ZERO:
                    pos.realized_pnl += sell_qty * (fill_price - pos.avg_entry_price)
                pos.qty = max(ZERO, pos.qty - delta_qty)
                pos.cost_basis = pos.qty * pos.avg_entry_price
                if pos.qty == ZERO:
                    pos.avg_entry_price = ZERO
                    pos.cost_basis = ZERO
                if self.buying_power_cap is not None and fill_price > ZERO:
                    self.buying_power_cap += sell_qty * fill_price

            pos.updated_at_ms = int(report.timestamp_ms)

        if lock is not None:
            lock.cumulative_filled_qty = max(lock.cumulative_filled_qty, cum_filled)
            lock.status = status_str
            lock.updated_at_ms = int(report.timestamp_ms)
            if status_str in TERMINAL_STATUSES:
                self.pending_orders.pop(cid, None)

    async def restore_from_db(self, db_pool: asyncpg.Pool, venue: str | None = None) -> None:
        """Warm THIS lane's PortfolioView on boot or leader failover from PostgreSQL."""
        target_venue = venue or self.venue.value
        if target_venue != self.venue.value:
            raise ValueError(
                f"Venue mismatch in restore_from_db: {target_venue} != {self.venue.value}"
            )

        self.positions.clear()
        self.pending_orders.clear()
        self.buying_power_cap = None

        async with db_pool.acquire() as conn:
            snap_row = await conn.fetchrow(
                """
                SELECT buying_power, cash
                FROM portfolio_snapshots
                WHERE venue = $1
                ORDER BY ts DESC
                LIMIT 1
                """,
                target_venue,
            )
            if snap_row is not None:
                bp = (
                    snap_row["buying_power"]
                    if snap_row["buying_power"] is not None
                    else snap_row["cash"]
                )
                if bp is not None:
                    self.buying_power_cap = Decimal(str(bp))

            pos_rows = await conn.fetch(
                """
                SELECT
                    o.symbol,
                    COALESCE(SUM(CASE WHEN o.side = 'BUY' THEN e.qty ELSE -e.qty END), 0) AS net_qty,
                    COALESCE(
                        SUM(CASE WHEN o.side = 'BUY' THEN e.qty * e.price ELSE 0 END)
                        / NULLIF(SUM(CASE WHEN o.side = 'BUY' THEN e.qty ELSE 0 END), 0),
                        0
                    ) AS avg_buy_price
                FROM orders o
                JOIN executions e ON e.order_id = o.order_id
                WHERE o.venue = $1
                GROUP BY o.symbol
                """,
                target_venue,
            )
            for row in pos_rows:
                net_qty = Decimal(str(row["net_qty"]))
                avg_px = Decimal(str(row["avg_buy_price"]))
                if net_qty > ZERO:
                    self.positions[row["symbol"]] = SymbolPosition(
                        symbol=row["symbol"],
                        qty=net_qty,
                        avg_entry_price=avg_px,
                        cost_basis=net_qty * avg_px,
                    )

            open_rows = await conn.fetch(
                """
                SELECT client_order_id, symbol, side, qty, status
                FROM orders
                WHERE venue = $1
                  AND status IN ('CREATED', 'SUBMITTING', 'NEW', 'PARTIALLY_FILLED')
                """,
                target_venue,
            )
            for row in open_rows:
                cid = row["client_order_id"]
                self.pending_orders[cid] = PendingOrderLock(
                    client_order_id=cid,
                    symbol=row["symbol"],
                    action=str(row["side"]).upper(),
                    ordered_qty=_to_dec(row["qty"]),
                    status=str(row["status"]).upper(),
                )

        log.info(
            "portfolio_view_restored",
            venue=target_venue,
            open_positions={s: str(p.qty) for s, p in self.positions.items() if p.qty > ZERO},
            pending_orders=len(self.pending_orders),
            buying_power_cap=(
                str(self.buying_power_cap) if self.buying_power_cap is not None else None
            ),
        )
