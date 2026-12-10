"""In-memory FakeBrokerAdapter for offline unit, property, and handover tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from common.conncheck import ProbeResult

from executor.adapters.rules import AssetRules
from executor.domain import (
    AccountSummary,
    ActionRecord,
    AssetBalance,
    ClientIDCodec,
    ClientIDCodecs,
    DuplicateClientOrderError,
    ExecutionReport,
    OrderRequest,
    OrderResponse,
    OrderState,
    OrderStatus,
    Position,
    SubmitInDoubtError,
    TimeInForce,
    Venue,
)


class FakeBrokerAdapter:
    """Deterministic in-memory ExtendedBrokerAdapter + SignedProber for tests."""

    def __init__(
        self,
        venue: Venue = Venue.OKX_DEMO,
        *,
        cash: Decimal = Decimal(10000),
        equity: Decimal | None = None,
        buying_power: Decimal | None = None,
        realized_pnl_today: Decimal = Decimal(0),
        realized_pnl_week: Decimal = Decimal(0),
        positions: list[Position] | None = None,
        actions: list[ActionRecord] | None = None,
        auto_fill: bool = False,
        fill_price: Decimal = Decimal(50000),
    ) -> None:
        self.venue = venue
        self._codec: ClientIDCodec = ClientIDCodecs.for_venue(venue)
        self.cash = cash
        self.buying_power = cash if buying_power is None else buying_power
        self.realized_pnl_today = realized_pnl_today
        self.realized_pnl_week = realized_pnl_week
        self.positions: list[Position] = list(positions or [])
        self.actions: list[ActionRecord] = list(actions or [])
        self._explicit_equity = equity
        self.auto_fill = auto_fill
        self.fill_price = fill_price

        self.orders_by_client_id: dict[str, OrderState] = {}
        self.submitted_requests: list[OrderRequest] = []
        self.cancel_all_calls: int = 0
        self.connect_calls: int = 0
        self.close_calls: int = 0
        self.poll_calls: int = 0
        self.ws_connect_calls: int = 0
        self.raise_on_submit: Exception | None = None
        self.ws_queue: asyncio.Queue[ExecutionReport | Exception | None] = asyncio.Queue()

        quote = venue.quote_currency
        self._rules: dict[str, AssetRules] = {
            f"BTC/{quote}": AssetRules(
                symbol=f"BTC/{quote}",
                vendor_symbol=f"BTC{quote}",
                tradable=True,
                fractionable=True,
                shortable=False,
                min_order_size=Decimal("0.0001"),
                min_trade_increment=Decimal("0.0001"),
                price_increment=Decimal("0.01"),
                min_notional=Decimal(1),
            ),
            f"ETH/{quote}": AssetRules(
                symbol=f"ETH/{quote}",
                vendor_symbol=f"ETH{quote}",
                tradable=True,
                fractionable=True,
                shortable=False,
                min_order_size=Decimal("0.001"),
                min_trade_increment=Decimal("0.001"),
                price_increment=Decimal("0.01"),
                min_notional=Decimal(1),
            ),
        }

    @property
    def candle_source(self) -> str:
        return self.venue.candle_source

    @property
    def client_ids(self) -> ClientIDCodec:
        return self._codec

    def set_rules(self, rules: AssetRules) -> None:
        self._rules[rules.symbol] = rules

    async def connect(self) -> None:
        self.connect_calls += 1

    async def close(self) -> None:
        self.close_calls += 1
        await self.ws_queue.put(None)

    async def get_asset_rules(self, symbol: str) -> AssetRules:
        if symbol in self._rules:
            return self._rules[symbol]
        return AssetRules(
            symbol=symbol,
            vendor_symbol=symbol.replace("/", ""),
            tradable=True,
            fractionable=True,
            shortable=False,
            min_order_size=Decimal("0.0001"),
            min_trade_increment=Decimal("0.0001"),
            price_increment=Decimal("0.01"),
            min_notional=Decimal(1),
        )

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        if self.raise_on_submit is not None:
            exc = self.raise_on_submit
            raise exc
        if order.client_order_id in self.orders_by_client_id:
            raise DuplicateClientOrderError(order.client_order_id)

        self.submitted_requests.append(order)
        wire_id = self._codec.to_venue(order.client_order_id)
        broker_id = f"fake-{uuid4().hex[:12]}"
        effective_tif = (
            TimeInForce.GTC if order.time_in_force == TimeInForce.DAY else order.time_in_force
        )
        status = OrderStatus.FILLED if self.auto_fill else OrderStatus.NEW
        qty = order.quantity
        if qty is None and order.notional is not None and self.fill_price > Decimal(0):
            qty = (order.notional / self.fill_price).quantize(Decimal("0.0001"))

        state = OrderState(
            order_id=str(uuid4()),
            client_order_id=order.client_order_id,
            venue_client_id=wire_id,
            broker_order_id=broker_id,
            signal_id=order.signal_id,
            venue=self.venue,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            time_in_force=effective_tif,
            status=status,
            ordered_qty=qty,
            ordered_notional=order.notional,
            filled_qty=(qty or Decimal(0)) if self.auto_fill else Decimal(0),
            remaining_qty=Decimal(0) if self.auto_fill else (qty or Decimal(0)),
            avg_fill_price=self.fill_price if self.auto_fill else Decimal(0),
            limit_price=order.limit_price,
        )
        self.orders_by_client_id[order.client_order_id] = state
        return OrderResponse(
            client_order_id=order.client_order_id,
            venue_client_id=wire_id,
            broker_order_id=broker_id,
            status=status,
            accepted_at=datetime.now(UTC),
            effective_tif=effective_tif,
            quantized_qty=qty,
            quantized_price=order.limit_price,
        )

    async def cancel_order(self, client_order_id: str, symbol: str | None = None) -> None:
        st = self.orders_by_client_id.get(client_order_id)
        if st is not None and not st.status.is_terminal:
            st.status = OrderStatus.CANCELED
            st.updated_at = datetime.now(UTC)

    async def cancel_all_open_orders(self) -> int:
        self.cancel_all_calls += 1
        canceled = 0
        for st in self.orders_by_client_id.values():
            if not st.status.is_terminal:
                st.status = OrderStatus.CANCELED
                st.updated_at = datetime.now(UTC)
                canceled += 1
        return canceled

    async def get_order_status(
        self, client_order_id: str, symbol: str | None = None
    ) -> OrderState | None:
        self.poll_calls += 1
        return self.orders_by_client_id.get(client_order_id)

    async def get_assets(self) -> list[AssetBalance]:
        quote = self.venue.quote_currency
        balances = [
            AssetBalance(
                asset=quote,
                available=self.buying_power,
                locked=max(Decimal(0), self.cash - self.buying_power),
            )
        ]
        for pos in self.positions:
            if pos.qty > Decimal(0):
                balances.append(
                    AssetBalance(asset=pos.symbol.split("/")[0], available=pos.qty, locked=Decimal(0))
                )
        return balances

    async def get_positions(self) -> list[Position]:
        return [p for p in self.positions if p.qty > Decimal(0)]

    async def get_account(self) -> AccountSummary:
        pos_mv = sum((p.market_value for p in self.positions), Decimal(0))
        unrealized = sum((p.unrealized_pnl for p in self.positions), Decimal(0))
        equity = self._explicit_equity if self._explicit_equity is not None else self.cash + pos_mv
        return AccountSummary(
            venue=self.venue,
            quote_currency=self.venue.quote_currency,
            equity=equity,
            cash=self.cash,
            buying_power=self.buying_power,
            non_marginable_buying_power=self.buying_power,
            unrealized_pnl=unrealized,
            realized_pnl_today=self.realized_pnl_today,
            realized_pnl_week=self.realized_pnl_week,
        )

    async def list_recent_actions(
        self, limit: int = 10, fills_only: bool = False
    ) -> list[ActionRecord]:
        items = self.actions
        if fills_only:
            items = [a for a in items if a.kind.value in {"FILL", "PARTIAL_FILL"}]
        return items[:limit]

    async def stream_order_updates(self) -> AsyncIterator[ExecutionReport]:
        self.ws_connect_calls += 1
        while True:
            item = await self.ws_queue.get()
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield item

    async def probe_signed_rest(self) -> ProbeResult:
        return ProbeResult(venue=self.venue.value, probe="rest_signed", ok=True, ms=1)

    async def probe_private_ws(self) -> ProbeResult:
        return ProbeResult(venue=self.venue.value, probe="ws_private", ok=True, ms=1)


__all__ = ["FakeBrokerAdapter", "SubmitInDoubtError"]
