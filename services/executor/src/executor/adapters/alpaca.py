"""Alpaca Paper trading adapter (alpaca_paper)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

import httpx
from websockets.exceptions import WebSocketException

from common.conncheck import ErrorCategory, ProbeResult, classify_exception, classify_http_failure
from common.paper_gate import (
    PaperGateTransport,
    PaperGateViolationError,
    guarded_ws_connect,
    validate_ws_url,
)
from executor.adapters.rules import (
    AssetRules,
    PassthroughClientIDCodec,
    quantize_and_validate,
)
from executor.config import ExecutorSettings
from executor.domain import (
    AccountSummary,
    ActionRecord,
    AssetBalance,
    DuplicateClientOrderError,
    ExecutionReport,
    OrderRequest,
    OrderResponse,
    OrderState,
    OrderStatus,
    OrderType,
    Position,
    RiskRejectedError,
    Side,
    SubmitInDoubtError,
    TimeInForce,
    Venue,
    loads_decimal,
    normalize_symbol,
)


class AlpacaPaperAdapter:
    """Alpaca Paper Crypto REST + trade_updates WebSocket adapter."""

    venue: Venue = Venue.ALPACA_PAPER

    def __init__(
        self,
        settings: ExecutorSettings,
        price_repo: Any,
        order_store: Any,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not settings.alpaca_is_paper:
            raise RuntimeError("ALPACA_IS_PAPER=true is required for AlpacaPaperAdapter")
        self._settings = settings
        self._price_repo = price_repo
        self._order_store = order_store
        self._codec = PassthroughClientIDCodec()
        self._rules_cache: dict[str, AssetRules] = {}
        self.ws_connected: bool = False
        self._client = httpx.AsyncClient(
            base_url=settings.alpaca_trade_api_url.rstrip("/"),
            transport=PaperGateTransport(
                venue=self.venue.value,
                trading_mode=settings.trading_mode,
                inner=http_transport,
            ),
            headers={
                "APCA-API-KEY-ID": settings.alpaca_api_key.get_secret_value(),
                "APCA-API-SECRET-KEY": settings.alpaca_api_secret.get_secret_value(),
            },
            timeout=httpx.Timeout(8.0, connect=4.0),
        )

    @property
    def candle_source(self) -> str:
        return self.venue.candle_source

    @property
    def client_ids(self) -> PassthroughClientIDCodec:
        return self._codec

    async def connect(self) -> None:
        await self.get_account()
        for sym in ("BTC/USD", "ETH/USD"):
            await self.get_asset_rules(sym)

    async def close(self) -> None:
        await self._client.aclose()

    async def get_asset_rules(self, symbol: str) -> AssetRules:
        norm = normalize_symbol(symbol)
        if norm in self._rules_cache:
            return self._rules_cache[norm]
        resp = await self._client.get(f"/v2/assets/{norm.replace('/', '')}")
        resp.raise_for_status()
        data = loads_decimal(resp.text)
        rules = AssetRules(
            symbol=norm,
            vendor_symbol=norm,
            tradable=bool(data.get("tradable", True)),
            fractionable=bool(data.get("fractionable", True)),
            shortable=False,
            min_order_size=Decimal(str(data.get("min_order_size", "0.0001"))),
            min_trade_increment=Decimal(str(data.get("min_trade_increment", "0.0001"))),
            price_increment=Decimal(str(data.get("price_increment", "0.01"))),
            min_notional=Decimal("1.00"),
        )
        self._rules_cache[norm] = rules
        return rules

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        if not order.symbol.endswith("/USD"):
            raise RiskRejectedError(
                "RISK_INVALID", f"Alpaca only supports /USD pairs, got {order.symbol}"
            )
        if order.time_in_force == TimeInForce.FOK:
            raise RiskRejectedError("RISK_UNSUPPORTED", "Alpaca crypto does not support FOK")
        effective_tif = (
            TimeInForce.GTC if order.time_in_force == TimeInForce.DAY else order.time_in_force
        )
        rules = await self.get_asset_rules(order.symbol)
        last_price, _ = await self._price_repo.get_last_price(order.symbol, self.candle_source)
        q_qty, q_notional, q_price = quantize_and_validate(
            rules, order.order_type, order.quantity, order.notional, order.limit_price, last_price
        )

        wire_id = self._codec.to_venue(order.client_order_id)
        payload: dict[str, str] = {
            "symbol": rules.vendor_symbol,
            "side": order.side.value.lower(),
            "type": order.order_type.value.lower(),
            "time_in_force": effective_tif.value.lower(),
            "client_order_id": wire_id,
        }
        if q_qty is not None:
            payload["qty"] = str(q_qty)
        elif q_notional is not None:
            payload["notional"] = str(q_notional)
        if q_price is not None:
            payload["limit_price"] = str(q_price)

        try:
            resp = await self._client.post("/v2/orders", json=payload)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise SubmitInDoubtError(f"Alpaca submit timeout/network error: {exc}") from exc

        if resp.status_code >= 500:
            raise SubmitInDoubtError(f"Alpaca HTTP {resp.status_code}: {resp.text}")
        if resp.status_code in (403, 422):
            body = loads_decimal(resp.text) if resp.text else {}
            msg = str(body.get("message", resp.text))
            if "client_order_id" in msg.lower() and "unique" in msg.lower():
                raise DuplicateClientOrderError(order.client_order_id)
            code = "RISK_BUYING_POWER" if resp.status_code == 403 else "RISK_INVALID"
            raise RiskRejectedError(code, msg)
        resp.raise_for_status()

        data = loads_decimal(resp.text)
        return OrderResponse(
            client_order_id=order.client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(data["id"]),
            status=OrderStatus.NEW,
            accepted_at=datetime.now(UTC),
            effective_tif=effective_tif,
            quantized_qty=q_qty,
            quantized_price=q_price,
        )

    async def cancel_order(self, client_order_id: str, symbol: str | None = None) -> None:
        state = await self.get_order_status(client_order_id, symbol=symbol)
        if state and state.broker_order_id:
            resp = await self._client.delete(f"/v2/orders/{state.broker_order_id}")
            if resp.status_code not in (200, 204, 404, 422):
                resp.raise_for_status()

    async def cancel_all_open_orders(self) -> int:
        resp = await self._client.delete("/v2/orders")
        resp.raise_for_status()
        items = loads_decimal(resp.text) if resp.text else []
        return len(items) if isinstance(items, list) else 0

    async def get_order_status(
        self, client_order_id: str, symbol: str | None = None
    ) -> OrderState | None:
        wire_id = self._codec.to_venue(client_order_id)
        resp = await self._client.get(
            "/v2/orders:by_client_order_id", params={"client_order_id": wire_id}
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        status_map = {
            "new": OrderStatus.NEW,
            "pending_new": OrderStatus.NEW,
            "accepted": OrderStatus.NEW,
            "partially_filled": OrderStatus.PARTIALLY_FILLED,
            "filled": OrderStatus.FILLED,
            "canceled": OrderStatus.CANCELED,
            "done_for_day": OrderStatus.CANCELED,
            "expired": OrderStatus.EXPIRED,
            "rejected": OrderStatus.REJECTED,
        }
        filled = Decimal(str(d.get("filled_qty") or "0"))
        ordered = Decimal(str(d["qty"])) if d.get("qty") else None
        return OrderState(
            order_id="",
            client_order_id=client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(d["id"]),
            signal_id=None,
            venue=self.venue,
            symbol=normalize_symbol(str(d["symbol"])),
            side=Side(str(d["side"]).upper()),
            order_type=OrderType(str(d["type"]).upper()),
            time_in_force=TimeInForce(str(d.get("time_in_force") or "GTC").upper()),
            status=status_map.get(str(d["status"]).lower(), OrderStatus.NEW),
            ordered_qty=ordered,
            ordered_notional=Decimal(str(d["notional"])) if d.get("notional") else None,
            filled_qty=filled,
            remaining_qty=max(Decimal(0), ordered - filled) if ordered else Decimal(0),
            avg_fill_price=Decimal(str(d.get("filled_avg_price") or "0")),
        )

    async def get_account(self) -> AccountSummary:
        resp = await self._client.get("/v2/account")
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        equity = Decimal(str(d["equity"]))
        cash = Decimal(str(d["cash"]))
        bp = Decimal(str(d.get("non_marginable_buying_power") or d["buying_power"]))
        last_eq = Decimal(str(d.get("last_equity") or equity))
        pnl_today, pnl_week = await self._order_store.get_pnl_metrics(
            self.venue, current_equity=equity, fallback_daily=equity - last_eq
        )
        return AccountSummary(
            venue=self.venue,
            quote_currency="USD",
            equity=equity,
            cash=cash,
            buying_power=bp,
            non_marginable_buying_power=bp,
            unrealized_pnl=equity - cash,
            realized_pnl_today=pnl_today,
            realized_pnl_week=pnl_week,
            pattern_day_trader=bool(d.get("pattern_day_trader", False)),
            trading_blocked=bool(d.get("trading_blocked", False)),
        )

    async def get_positions(self) -> list[Position]:
        resp = await self._client.get("/v2/positions")
        resp.raise_for_status()
        items = loads_decimal(resp.text)
        positions: list[Position] = []
        for p in items:
            qty = Decimal(str(p["qty"]))
            if qty <= Decimal(0):
                continue
            positions.append(
                Position(
                    venue=self.venue,
                    symbol=normalize_symbol(str(p["symbol"])),
                    qty=qty,
                    avg_entry_price=Decimal(str(p["avg_entry_price"])),
                    market_price=Decimal(str(p["current_price"])),
                    market_value=Decimal(str(p["market_value"])),
                    unrealized_pnl=Decimal(str(p["unrealized_pl"])),
                )
            )
        return positions

    async def get_assets(self) -> list[AssetBalance]:
        acct = await self.get_account()
        positions = await self.get_positions()
        balances = [
            AssetBalance(
                asset="USD",
                available=acct.buying_power,
                locked=max(Decimal(0), acct.cash - acct.buying_power),
            )
        ]
        for p in positions:
            base = p.symbol.split("/")[0]
            balances.append(AssetBalance(asset=base, available=p.qty, locked=Decimal(0)))
        return balances

    async def list_recent_actions(
        self, limit: int = 10, fills_only: bool = False
    ) -> list[ActionRecord]:
        return await self._order_store.list_recent_actions(
            venue=self.venue, limit=limit, fills_only=fills_only
        )

    def parse_ws_frame(self, raw: str | bytes) -> ExecutionReport | None:
        """Parse a single Alpaca trade_updates WebSocket frame into ExecutionReport."""
        msg = loads_decimal(raw)
        if msg.get("stream") != "trade_updates":
            return None
        data = msg["data"]
        raw_event = str(data.get("event", "")).lower()
        ev_alias: dict[
            str,
            tuple[Literal["new", "partial_fill", "fill", "canceled", "expired", "rejected"], OrderStatus],
        ] = {
            "pending_new": ("new", OrderStatus.NEW),
            "new": ("new", OrderStatus.NEW),
            "accepted": ("new", OrderStatus.NEW),
            "partial_fill": ("partial_fill", OrderStatus.PARTIALLY_FILLED),
            "fill": ("fill", OrderStatus.FILLED),
            "canceled": ("canceled", OrderStatus.CANCELED),
            "done_for_day": ("canceled", OrderStatus.CANCELED),
            "expired": ("expired", OrderStatus.EXPIRED),
            "rejected": ("rejected", OrderStatus.REJECTED),
        }
        mapped = ev_alias.get(raw_event)
        if mapped is None:
            return None
        ev_type, status = mapped
        order = data.get("order", {})
        wire_id = str(order.get("client_order_id", ""))
        ordered_qty = Decimal(str(order["qty"])) if order.get("qty") else Decimal(0)
        filled_qty = Decimal(str(order.get("filled_qty") or "0"))
        remaining = max(Decimal(0), ordered_qty - filled_qty) if ordered_qty > Decimal(0) else Decimal(0)
        return ExecutionReport(
            event_id=str(data.get("execution_id") or order.get("id") or wire_id),
            exec_id=str(data.get("execution_id") or f"{order.get('id')}:{raw_event}"),
            client_order_id=self._codec.from_venue(wire_id),
            broker_order_id=str(order.get("id", "")),
            venue=self.venue,
            symbol=normalize_symbol(str(order.get("symbol", ""))),
            side=Side(str(order.get("side", "BUY")).upper()),
            status=status,
            event=ev_type,
            last_qty=Decimal(str(data.get("qty") or "0")),
            last_price=Decimal(str(data.get("price") or "0")),
            filled_qty=filled_qty,
            remaining_qty=remaining,
            avg_fill_price=Decimal(str(order.get("filled_avg_price") or "0")),
            fee=Decimal(0),
            timestamp=datetime.now(UTC),
        )

    async def stream_order_updates(self) -> AsyncIterator[ExecutionReport]:
        ws_url = validate_ws_url(
            self.venue.value,
            self._settings.trading_mode,
            self._settings.alpaca_trade_wss_url,
        )
        async with guarded_ws_connect(
            ws_url, self.venue.value, ping_interval=20, ping_timeout=10
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "action": "auth",
                        "key": self._settings.alpaca_api_key.get_secret_value(),
                        "secret": self._settings.alpaca_api_secret.get_secret_value(),
                    }
                )
            )
            await ws.send(
                json.dumps({"action": "listen", "data": {"streams": ["trade_updates"]}})
            )
            self.ws_connected = True
            try:
                async for raw in ws:
                    report = self.parse_ws_frame(raw)
                    if report is not None:
                        yield report
            finally:
                self.ws_connected = False

    async def probe_signed_rest(self) -> ProbeResult:
        t0 = time.monotonic()
        try:
            resp = await self._client.get("/v2/account")
            ms = int((time.monotonic() - t0) * 1000)
            if 200 <= resp.status_code < 300:
                return ProbeResult(venue=self.venue.value, probe="rest_signed", ok=True, ms=ms)
            err = classify_http_failure(resp.status_code, resp.text)
            return ProbeResult(
                venue=self.venue.value, probe="rest_signed", ok=False, ms=ms, error=err.value
            )
        except PaperGateViolationError:
            raise
        except (
            WebSocketException,
            httpx.HTTPError,
            OSError,
            TimeoutError,
            ValueError,
            RuntimeError,
        ) as exc:
            return ProbeResult(
                venue=self.venue.value,
                probe="rest_signed",
                ok=False,
                ms=int((time.monotonic() - t0) * 1000),
                error=classify_exception(exc).value,
            )

    async def probe_private_ws(self) -> ProbeResult:
        t0 = time.monotonic()
        try:
            ws_url = validate_ws_url(
                self.venue.value,
                self._settings.trading_mode,
                self._settings.alpaca_trade_wss_url,
            )
            async with asyncio.timeout(8.0):
                async with guarded_ws_connect(ws_url, self.venue.value) as ws:
                    await ws.send(
                        json.dumps(
                            {
                                "action": "auth",
                                "key": self._settings.alpaca_api_key.get_secret_value(),
                                "secret": self._settings.alpaca_api_secret.get_secret_value(),
                            }
                        )
                    )
                    frame = loads_decimal(await ws.recv())
                    ok = (
                        frame.get("stream") == "authorization"
                        and frame.get("data", {}).get("status") == "authorized"
                    )
                    return ProbeResult(
                        venue=self.venue.value,
                        probe="ws_private",
                        ok=ok,
                        ms=int((time.monotonic() - t0) * 1000),
                        error="" if ok else ErrorCategory.AUTH.value,
                    )
        except PaperGateViolationError:
            raise
        except (
            WebSocketException,
            httpx.HTTPError,
            OSError,
            TimeoutError,
            ValueError,
            RuntimeError,
        ) as exc:
            return ProbeResult(
                venue=self.venue.value,
                probe="ws_private",
                ok=False,
                ms=int((time.monotonic() - t0) * 1000),
                error=classify_exception(exc).value,
            )
