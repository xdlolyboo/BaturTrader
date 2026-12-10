"""Shared offline fixtures and in-memory repositories for tests/executor."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import fakeredis.aioredis
import pytest

_ROOT = Path(__file__).resolve().parents[2]
_EXECUTOR_SRC = str(_ROOT / "services" / "executor" / "src")
_TESTS_DIR = str(Path(__file__).resolve().parent)
for _p in (_EXECUTOR_SRC, _TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from executor.config import ExecutorSettings
from executor.domain import (
    AccountSummary,
    ActionKind,
    ActionRecord,
    OrderRequest,
    OrderState,
    OrderStatus,
    OrderType,
    RiskParameters,
    RiskRejectedError,
    Side,
    TimeInForce,
    Venue,
)


@pytest.fixture(autouse=True)
def _paper_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("OKX_SIMULATED_TRADING", "1")


class InMemoryPriceRepository:
    """In-memory PriceRepository strictly isolated by (symbol, source)."""

    def __init__(self) -> None:
        self._prices: dict[tuple[str, str], tuple[Decimal, datetime]] = {}

    def set_price(
        self,
        symbol: str,
        source: str,
        price: Decimal,
        ts: datetime | None = None,
    ) -> None:
        self._prices[(symbol, source)] = (price, ts or datetime.now(UTC))

    async def get_last_price(
        self,
        symbol: str,
        source: str,
        *,
        max_age_ms: int | None = None,
    ) -> tuple[Decimal, datetime]:
        item = self._prices.get((symbol, source))
        if item is None:
            raise RiskRejectedError(
                "RISK_FAT_FINGER",
                f"PRICE_TIMEFRAME_MISS: no 1Min bar for {symbol} source={source}",
            )
        price, ts = item
        if max_age_ms is not None:
            age_ms = (datetime.now(UTC) - ts).total_seconds() * 1000.0
            if age_ms > max_age_ms:
                raise RiskRejectedError(
                    "RISK_FAT_FINGER",
                    f"PRICE_STALE: {symbol} source={source}",
                )
        return price, ts

    async def get_last_price_allow_stale(
        self, symbol: str, source: str
    ) -> tuple[Decimal, datetime]:
        return self._prices.get((symbol, source), (Decimal(0), datetime.now(UTC)))

    get_last_price_AllowStaleForInspect = get_last_price_allow_stale


class InMemoryOrderStore:
    """In-memory order store enforcing global uq_orders_client_order_id & venue isolation."""

    def __init__(self, venue: Venue, *, shared_orders: dict[str, OrderState] | None = None) -> None:
        self.venue = venue
        self.orders: dict[str, OrderState] = (
            shared_orders if shared_orders is not None else {}
        )
        self.snapshots: list[AccountSummary] = []
        self.executions: list[dict[str, object]] = []
        self.pnl_today_override: Decimal | None = None
        self.pnl_week_override: Decimal | None = None

    async def ping(self) -> bool:
        return True

    async def reserve_or_get(self, state: OrderState) -> tuple[bool, OrderState | None]:
        if state.client_order_id in self.orders:
            return False, self.orders[state.client_order_id]
        self.orders[state.client_order_id] = state
        return True, None

    async def update_state(self, state: OrderState) -> None:
        self.orders[state.client_order_id] = state

    async def get_by_client_id(self, client_order_id: str) -> OrderState | None:
        st = self.orders.get(client_order_id)
        if st is not None and st.venue == self.venue:
            return st
        return None

    async def get_symbol_for_client_id(self, client_order_id: str) -> str | None:
        st = await self.get_by_client_id(client_order_id)
        return st.symbol if st else None

    async def list_open_orders(self, venue: Venue | None = None) -> list[OrderState]:
        target = venue or self.venue
        return [
            o
            for o in self.orders.values()
            if o.venue == target and not o.status.is_terminal
        ]

    async def get_avg_entry_price(
        self, venue: Venue, symbol: str, *, fallback: Decimal = Decimal(0)
    ) -> Decimal:
        total_qty = Decimal(0)
        total_cost = Decimal(0)
        for ex in self.executions:
            if ex["venue"] == venue and ex["symbol"] == symbol and ex["side"] == Side.BUY:
                q = Decimal(str(ex["qty"]))
                p = Decimal(str(ex["price"]))
                total_qty += q
                total_cost += q * p
        if total_qty > Decimal(0):
            return total_cost / total_qty
        return fallback

    async def get_pnl_metrics(
        self,
        venue: Venue,
        *,
        current_equity: Decimal,
        fallback_daily: Decimal = Decimal(0),
    ) -> tuple[Decimal, Decimal]:
        if self.pnl_today_override is not None and self.pnl_week_override is not None:
            return self.pnl_today_override, self.pnl_week_override
        now = datetime.now(UTC)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_ago = now - timedelta(days=7)
        venue_snaps = sorted(
            (s for s in self.snapshots if s.venue == venue),
            key=lambda s: s.as_of,
        )
        day_snaps = [s for s in venue_snaps if s.as_of >= midnight]
        week_snaps = [s for s in venue_snaps if s.as_of >= week_ago]
        pnl_today = (
            current_equity - day_snaps[0].equity if day_snaps else fallback_daily
        )
        pnl_week = (
            current_equity - week_snaps[0].equity if week_snaps else pnl_today
        )
        return pnl_today, pnl_week

    async def list_recent_actions(
        self,
        venue: Venue | None = None,
        *,
        limit: int = 10,
        fills_only: bool = False,
    ) -> list[ActionRecord]:
        target = venue or self.venue
        out: list[ActionRecord] = []
        for ex in self.executions:
            if ex["venue"] != target:
                continue
            status = OrderStatus(str(ex["status"]))
            kind = (
                ActionKind.PARTIAL_FILL
                if status == OrderStatus.PARTIALLY_FILLED
                else ActionKind.FILL
            )
            out.append(
                ActionRecord(
                    venue=target,
                    timestamp=ex["ts"],  # type: ignore[arg-type]
                    kind=kind,
                    symbol=str(ex["symbol"]),
                    side=Side(str(ex["side"])),
                    qty=Decimal(str(ex["qty"])),
                    price=Decimal(str(ex["price"])),
                    fee=Decimal(str(ex["fee"])),
                    exec_id=str(ex["broker_exec_id"]),
                    client_order_id=str(ex["client_order_id"]),
                    broker_order_id=str(ex.get("broker_order_id") or ""),
                    status=status,
                    reason=None,
                )
            )
        if not fills_only:
            for o in self.orders.values():
                if o.venue != target:
                    continue
                if o.status == OrderStatus.CANCELED:
                    kind = ActionKind.CANCEL
                elif o.status == OrderStatus.REJECTED:
                    kind = ActionKind.REJECT
                elif o.status == OrderStatus.EXPIRED:
                    kind = ActionKind.EXPIRE
                else:
                    continue
                out.append(
                    ActionRecord(
                        venue=target,
                        timestamp=o.updated_at,
                        kind=kind,
                        symbol=o.symbol,
                        side=o.side,
                        qty=o.ordered_qty or Decimal(0),
                        price=o.limit_price or Decimal(0),
                        fee=Decimal(0),
                        exec_id=None,
                        client_order_id=o.client_order_id,
                        broker_order_id=o.broker_order_id,
                        status=o.status,
                        reason=o.reject_reason,
                    )
                )
        out.sort(key=lambda a: a.timestamp, reverse=True)
        return out[:limit]


class InMemoryExecutionWriter:
    """In-memory execution writer enforcing uq_executions_venue_broker_exec_id."""

    def __init__(self, venue: Venue, order_store: InMemoryOrderStore | None = None) -> None:
        self.venue = venue
        self._order_store = order_store
        self.seen: set[tuple[Venue, str]] = set()
        self.rows: list[dict[str, object]] = []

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
        if broker_exec_id and (self.venue, broker_exec_id) in self.seen:
            return False
        if broker_exec_id:
            self.seen.add((self.venue, broker_exec_id))
        row = {
            "order_id": order_id,
            "venue": self.venue,
            "broker_exec_id": broker_exec_id,
            "price": price,
            "qty": qty,
            "fee": fee,
            "ts": ts,
        }
        self.rows.append(row)
        if self._order_store is not None:
            for o in self._order_store.orders.values():
                if o.order_id == order_id:
                    self._order_store.executions.append(
                        {
                            **row,
                            "symbol": o.symbol,
                            "side": o.side,
                            "client_order_id": o.client_order_id,
                            "broker_order_id": o.broker_order_id,
                            "status": o.status,
                        }
                    )
                    break
        return True


class InMemorySnapshotWriter:
    def __init__(self, order_store: InMemoryOrderStore) -> None:
        self.order_store = order_store

    async def write_snapshot(self, summary: AccountSummary, source: str) -> None:
        self.order_store.snapshots.append(summary)


class InMemoryHeartbeatWriter:
    def __init__(self) -> None:
        self.heartbeats: dict[str, dict[str, object]] = {}

    async def upsert_heartbeat(
        self,
        *,
        service_name: str,
        venue: Venue,
        status: str,
        ws_connected: bool,
        last_bar_age_ms: int | None = None,
    ) -> None:
        self.heartbeats[service_name] = {
            "venue": venue,
            "status": status,
            "ws_connected": ws_connected,
            "last_bar_age_ms": last_bar_age_ms,
        }


def make_settings(venue: Venue = Venue.OKX_DEMO, **overrides: object) -> ExecutorSettings:
    defaults: dict[str, object] = {
        "TRADING_MODE": "paper",
        "ENVIRONMENT": "local",
        "EXECUTOR_BROKER": venue,
        "OPS_CONTROL_TOKEN": "test-ops-control-token-32bytes-minimum",
        "DATABASE_URL": "postgresql://batur:batur@localhost:5432/baturtrade",
        "REDIS_URL": "redis://localhost:6379/0",
        "ALPACA_API_KEY": "alpaca-key",
        "ALPACA_API_SECRET": "alpaca-secret",
        "ALPACA_IS_PAPER": True,
        "BINANCE_API_KEY": "binance-key",
        "BINANCE_API_SECRET": "binance-secret",
        "BYBIT_API_KEY": "bybit-key",
        "BYBIT_API_SECRET": "bybit-secret",
        "OKX_API_KEY": "okx-key",
        "OKX_API_SECRET": "okx-secret",
        "OKX_API_PASSPHRASE": "okx-passphrase",
        "OKX_SIMULATED_TRADING": "1",
    }
    defaults.update(overrides)
    return ExecutorSettings(_env_file=None, **defaults)  # type: ignore[arg-type]


def make_order_request(
    *,
    venue: Venue = Venue.OKX_DEMO,
    symbol: str | None = None,
    side: Side = Side.BUY,
    order_type: OrderType = OrderType.LIMIT,
    quantity: Decimal | None = Decimal("0.1"),
    notional: Decimal | None = None,
    limit_price: Decimal | None = Decimal(50000),
    time_in_force: TimeInForce = TimeInForce.GTC,
    client_order_id: str | None = None,
    risk: RiskParameters | None = None,
) -> OrderRequest:
    resolved_symbol = symbol or f"BTC/{venue.quote_currency}"
    return OrderRequest(
        event_id=str(uuid4()),
        client_order_id=client_order_id or str(uuid4()),
        signal_id=str(uuid4()),
        venue=venue,
        symbol=resolved_symbol,
        side=side,
        order_type=order_type,
        quantity=quantity,
        notional=notional,
        limit_price=limit_price,
        time_in_force=time_in_force,
        risk=risk or RiskParameters(),
        intent_at=datetime.now(UTC),
    )


@pytest.fixture
def fake_redis() -> fakeredis.aioredis.FakeRedis:
    return fakeredis.aioredis.FakeRedis(decode_responses=True)
