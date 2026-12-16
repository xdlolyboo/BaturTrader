"""PostgreSQL asyncpg repositories for prices, orders, executions, snapshots, and heartbeats."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from executor.domain import (
    AccountSummary,
    ActionKind,
    ActionRecord,
    OrderState,
    OrderStatus,
    OrderType,
    RiskRejectedError,
    Side,
    TimeInForce,
    Venue,
)


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    if val is None:
        return Decimal(default)
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val))


def _row_to_order_state(row: asyncpg.Record) -> OrderState:
    ordered_qty = _to_decimal(row["qty"]) if row["qty"] is not None else None
    filled_qty = _to_decimal(row.get("filled_qty"), "0")
    remaining = (
        max(Decimal(0), ordered_qty - filled_qty)
        if ordered_qty is not None and ordered_qty > Decimal(0)
        else Decimal(0)
    )
    return OrderState(
        order_id=str(row["order_id"]),
        client_order_id=str(row["client_order_id"]),
        venue_client_id=str(row["client_order_id"]),
        broker_order_id=str(row["broker_order_id"]) if row["broker_order_id"] else None,
        signal_id=str(row["signal_id"]) if row["signal_id"] else None,
        venue=Venue(str(row["venue"])),
        symbol=str(row["symbol"]),
        side=Side(str(row["side"])),
        order_type=OrderType(str(row["order_type"])),
        time_in_force=TimeInForce(str(row["time_in_force"])),
        status=OrderStatus(str(row["status"])),
        ordered_qty=ordered_qty,
        ordered_notional=_to_decimal(row["notional"]) if row["notional"] is not None else None,
        filled_qty=filled_qty,
        remaining_qty=remaining,
        avg_fill_price=_to_decimal(row.get("avg_fill_price"), "0"),
        limit_price=_to_decimal(row["price"]) if row["price"] is not None else None,
        reject_reason=str(row["reject_reason"]) if row["reject_reason"] else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PriceRepository:
    """Reads latest canonical 1Min candle closes strictly scoped by source."""

    _QUERY = """
        SELECT close, ts
        FROM market_candles
        WHERE symbol = $1
          AND timeframe = '1Min'
          AND source = $2
        ORDER BY ts DESC
        LIMIT 1
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def get_last_price(
        self,
        symbol: str,
        source: str,
        *,
        max_age_ms: int | None = None,
    ) -> tuple[Decimal, datetime]:
        row = await self._pool.fetchrow(self._QUERY, symbol, source)
        if row is None:
            raise RiskRejectedError(
                "RISK_FAT_FINGER",
                f"PRICE_TIMEFRAME_MISS: no 1Min bar for {symbol} source={source}",
            )
        price = _to_decimal(row["close"])
        ts: datetime = row["ts"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        if max_age_ms is not None:
            # 1Min candles store the bar OPEN timestamp (`ts`) and are only emitted after
            # the 60s bar closes (`ts + 1 minute`). Measure staleness from bar close so a
            # freshly closed 1Min candle is not falsely rejected as >= 60,000ms stale.
            bar_close_ts = ts + timedelta(minutes=1)
            age_ms = max(0.0, (datetime.now(UTC) - bar_close_ts).total_seconds() * 1000.0)
            if age_ms > max_age_ms:
                raise RiskRejectedError(
                    "RISK_FAT_FINGER",
                    f"PRICE_STALE: {symbol} source={source} age_ms={int(age_ms)} > {max_age_ms}",
                )
        return price, ts

    async def get_last_price_allow_stale(
        self, symbol: str, source: str
    ) -> tuple[Decimal, datetime]:
        row = await self._pool.fetchrow(self._QUERY, symbol, source)
        if row is None:
            return Decimal(0), datetime.now(UTC)
        ts: datetime = row["ts"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        return _to_decimal(row["close"]), ts

    get_last_price_AllowStaleForInspect = get_last_price_allow_stale


class PostgresOrderStore:
    """Venue-scoped asyncpg persistence for orders and PnL/action queries."""

    def __init__(self, pool: asyncpg.Pool, *, venue: Venue) -> None:
        self._pool = pool
        self.venue = venue

    async def ping(self) -> bool:
        try:
            val = await self._pool.fetchval("SELECT 1")
            return val == 1
        except (asyncpg.PostgresError, OSError, TimeoutError):
            return False

    async def reserve_or_get(self, state: OrderState) -> tuple[bool, OrderState | None]:
        signal_uuid = UUID(state.signal_id) if state.signal_id else None
        inserted = await self._pool.fetchval(
            """
            INSERT INTO orders (
                order_id, client_order_id, broker_order_id, signal_id, venue,
                symbol, side, order_type, qty, notional, price,
                time_in_force, status, reject_reason, created_at, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)
            ON CONFLICT (client_order_id) DO NOTHING
            RETURNING order_id
            """,
            UUID(state.order_id),
            state.client_order_id,
            state.broker_order_id,
            signal_uuid,
            self.venue.value,
            state.symbol,
            state.side.value,
            state.order_type.value,
            state.ordered_qty,
            state.ordered_notional,
            state.limit_price,
            state.time_in_force.value,
            state.status.value,
            state.reject_reason,
            state.created_at,
            state.updated_at,
        )
        if inserted is not None:
            return True, None
        existing = await self.get_by_client_id(state.client_order_id)
        return False, existing

    async def update_state(self, state: OrderState) -> None:
        await self._pool.execute(
            """
            UPDATE orders
            SET broker_order_id = $2,
                time_in_force = $3,
                qty = COALESCE($4, qty),
                price = COALESCE($5, price),
                status = $6,
                reject_reason = $7,
                updated_at = $8
            WHERE client_order_id = $1
              AND venue = $9
            """,
            state.client_order_id,
            state.broker_order_id,
            state.time_in_force.value,
            state.ordered_qty,
            state.limit_price,
            state.status.value,
            state.reject_reason,
            state.updated_at,
            self.venue.value,
        )

    async def get_by_client_id(self, client_order_id: str) -> OrderState | None:
        row = await self._pool.fetchrow(
            """
            SELECT o.*,
                   COALESCE(e.filled_qty, 0) AS filled_qty,
                   COALESCE(e.avg_fill_price, 0) AS avg_fill_price
            FROM orders o
            LEFT JOIN LATERAL (
                SELECT SUM(qty) AS filled_qty,
                       CASE WHEN SUM(qty) > 0 THEN SUM(price * qty) / SUM(qty) ELSE 0 END AS avg_fill_price
                FROM executions ex
                WHERE ex.order_id = o.order_id AND ex.venue = o.venue
            ) e ON TRUE
            WHERE o.client_order_id = $1
              AND o.venue = $2
            """,
            client_order_id,
            self.venue.value,
        )
        return _row_to_order_state(row) if row is not None else None

    async def get_symbol_for_client_id(self, client_order_id: str) -> str | None:
        val = await self._pool.fetchval(
            "SELECT symbol FROM orders WHERE client_order_id = $1 AND venue = $2",
            client_order_id,
            self.venue.value,
        )
        return str(val) if val is not None else None

    async def list_open_orders(self, venue: Venue | None = None) -> list[OrderState]:
        target_venue = (venue or self.venue).value
        rows = await self._pool.fetch(
            """
            SELECT o.*,
                   COALESCE(e.filled_qty, 0) AS filled_qty,
                   COALESCE(e.avg_fill_price, 0) AS avg_fill_price
            FROM orders o
            LEFT JOIN LATERAL (
                SELECT SUM(qty) AS filled_qty,
                       CASE WHEN SUM(qty) > 0 THEN SUM(price * qty) / SUM(qty) ELSE 0 END AS avg_fill_price
                FROM executions ex
                WHERE ex.order_id = o.order_id AND ex.venue = o.venue
            ) e ON TRUE
            WHERE o.venue = $1
              AND o.status IN ('CREATED', 'SUBMITTING', 'NEW', 'PARTIALLY_FILLED')
            ORDER BY o.created_at DESC
            """,
            target_venue,
        )
        return [_row_to_order_state(r) for r in rows]

    async def get_avg_entry_price(
        self,
        venue: Venue,
        symbol: str,
        *,
        fallback: Decimal = Decimal(0),
    ) -> Decimal:
        val = await self._pool.fetchval(
            """
            SELECT CASE WHEN SUM(e.qty) > 0
                        THEN SUM(e.price * e.qty) / SUM(e.qty)
                        ELSE NULL END
            FROM executions e
            JOIN orders o ON e.order_id = o.order_id AND e.venue = o.venue
            WHERE o.venue = $1
              AND o.symbol = $2
              AND o.side = 'BUY'
            """,
            venue.value,
            symbol,
        )
        return _to_decimal(val) if val is not None else fallback

    async def get_pnl_metrics(
        self,
        venue: Venue,
        *,
        current_equity: Decimal,
        fallback_daily: Decimal = Decimal(0),
    ) -> tuple[Decimal, Decimal]:
        now = datetime.now(UTC)
        utc_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_ago = now - timedelta(days=7)

        day_start_eq = await self._pool.fetchval(
            """
            SELECT equity
            FROM portfolio_snapshots
            WHERE venue = $1 AND ts >= $2
            ORDER BY ts ASC
            LIMIT 1
            """,
            venue.value,
            utc_midnight,
        )
        week_start_eq = await self._pool.fetchval(
            """
            SELECT equity
            FROM portfolio_snapshots
            WHERE venue = $1 AND ts >= $2
            ORDER BY ts ASC
            LIMIT 1
            """,
            venue.value,
            week_ago,
        )
        pnl_today = (
            current_equity - _to_decimal(day_start_eq)
            if day_start_eq is not None
            else fallback_daily
        )
        pnl_week = (
            current_equity - _to_decimal(week_start_eq)
            if week_start_eq is not None
            else pnl_today
        )
        return pnl_today, pnl_week

    async def list_recent_actions(
        self,
        venue: Venue | None = None,
        *,
        limit: int = 10,
        fills_only: bool = False,
    ) -> list[ActionRecord]:
        target_venue = venue or self.venue
        if fills_only:
            rows = await self._pool.fetch(
                """
                SELECT e.ts AS timestamp,
                       CASE WHEN o.status = 'PARTIALLY_FILLED'
                            THEN 'PARTIAL_FILL'
                            ELSE 'FILL' END AS kind,
                       o.symbol,
                       o.side,
                       e.qty,
                       e.price,
                       COALESCE(e.fee, 0) AS fee,
                       e.broker_exec_id AS exec_id,
                       o.client_order_id,
                       o.broker_order_id,
                       o.status,
                       o.reject_reason AS reason
                FROM executions e
                JOIN orders o ON e.order_id = o.order_id AND e.venue = o.venue
                WHERE e.venue = $1
                ORDER BY e.ts DESC
                LIMIT $2
                """,
                target_venue.value,
                limit,
            )
        else:
            rows = await self._pool.fetch(
                """
                SELECT * FROM (
                    SELECT e.ts AS timestamp,
                           CASE WHEN o.status = 'PARTIALLY_FILLED'
                                THEN 'PARTIAL_FILL'
                                ELSE 'FILL' END AS kind,
                           o.symbol,
                           o.side,
                           e.qty,
                           e.price,
                           COALESCE(e.fee, 0) AS fee,
                           e.broker_exec_id AS exec_id,
                           o.client_order_id,
                           o.broker_order_id,
                           o.status,
                           o.reject_reason AS reason
                    FROM executions e
                    JOIN orders o ON e.order_id = o.order_id AND e.venue = o.venue
                    WHERE e.venue = $1
                    UNION ALL
                    SELECT o.updated_at AS timestamp,
                           CASE o.status
                               WHEN 'CANCELED' THEN 'CANCEL'
                               WHEN 'REJECTED' THEN 'REJECT'
                               WHEN 'EXPIRED' THEN 'EXPIRE'
                           END AS kind,
                           o.symbol,
                           o.side,
                           COALESCE(o.qty, 0) AS qty,
                           COALESCE(o.price, 0) AS price,
                           0::NUMERIC AS fee,
                           NULL::TEXT AS exec_id,
                           o.client_order_id,
                           o.broker_order_id,
                           o.status,
                           o.reject_reason AS reason
                    FROM orders o
                    WHERE o.venue = $1
                      AND o.status IN ('CANCELED', 'REJECTED', 'EXPIRED')
                ) actions
                ORDER BY timestamp DESC
                LIMIT $2
                """,
                target_venue.value,
                limit,
            )

        return [
            ActionRecord(
                venue=target_venue,
                timestamp=r["timestamp"],
                kind=ActionKind(str(r["kind"])),
                symbol=str(r["symbol"]),
                side=Side(str(r["side"])),
                qty=_to_decimal(r["qty"]),
                price=_to_decimal(r["price"]),
                fee=_to_decimal(r["fee"]),
                exec_id=str(r["exec_id"]) if r["exec_id"] else None,
                client_order_id=str(r["client_order_id"]),
                broker_order_id=str(r["broker_order_id"]) if r["broker_order_id"] else None,
                status=OrderStatus(str(r["status"])),
                reason=str(r["reason"]) if r["reason"] else None,
            )
            for r in rows
        ]


class PostgresExecutionWriter:
    """Venue-scoped deduplicated execution writer."""

    def __init__(self, pool: asyncpg.Pool, *, venue: Venue) -> None:
        self._pool = pool
        self.venue = venue

    async def record_execution(
        self,
        order_id: str,
        *,
        broker_exec_id: str,
        price: Decimal,
        qty: Decimal,
        fee: Decimal,
        ts: datetime,
    ) -> bool:
        exec_uuid = uuid4()
        inserted = await self._pool.fetchval(
            """
            INSERT INTO executions (
                exec_id, order_id, venue, broker_exec_id, price, qty, fee, ts
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (venue, broker_exec_id) WHERE broker_exec_id IS NOT NULL DO NOTHING
            RETURNING exec_id
            """,
            exec_uuid,
            UUID(order_id),
            self.venue.value,
            broker_exec_id or None,
            price,
            qty,
            fee,
            ts,
        )
        return inserted is not None


class PortfolioSnapshotWriter:
    """Writes periodic MTM portfolio_snapshots rows per venue."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def write_snapshot(self, summary: AccountSummary, source: str) -> None:
        await self._pool.execute(
            """
            INSERT INTO portfolio_snapshots (
                ts, venue, source, equity, cash, buying_power, unrealized_pnl
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (ts, venue) DO UPDATE
            SET equity = EXCLUDED.equity,
                cash = EXCLUDED.cash,
                buying_power = EXCLUDED.buying_power,
                unrealized_pnl = EXCLUDED.unrealized_pnl
            """,
            summary.as_of,
            summary.venue.value,
            source,
            summary.equity,
            summary.cash,
            summary.buying_power,
            summary.unrealized_pnl,
        )


class HeartbeatWriter:
    """Upserts non-sensitive executor liveness into showcase_heartbeats."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def upsert_heartbeat(
        self,
        *,
        service_name: str,
        venue: Venue,
        status: str,
        ws_connected: bool,
        last_bar_age_ms: int | None = None,
    ) -> None:
        await self._pool.execute(
            """
            INSERT INTO showcase_heartbeats (
                service_name, venue, status, ws_connected, last_bar_age_ms, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, now())
            ON CONFLICT (service_name) DO UPDATE
            SET venue = EXCLUDED.venue,
                status = EXCLUDED.status,
                ws_connected = EXCLUDED.ws_connected,
                last_bar_age_ms = EXCLUDED.last_bar_age_ms,
                updated_at = now()
            """,
            service_name,
            venue.value,
            status,
            ws_connected,
            last_bar_age_ms,
        )
