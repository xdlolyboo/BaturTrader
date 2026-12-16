"""Bybit V5 Spot Testnet trading adapter (bybit_testnet)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlencode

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
    compute_cex_account_summary,
    compute_cex_positions,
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


def _parse_bybit_tif(raw: str | None) -> TimeInForce:
    val = str(raw or "GTC").upper()
    if val in {"GTC", "IOC", "FOK", "DAY"}:
        return TimeInForce(val)
    return TimeInForce.GTC


class BybitTestnetAdapter:
    """Bybit V5 Spot Testnet REST + Private WebSocket adapter."""

    venue: Venue = Venue.BYBIT_TESTNET

    def __init__(
        self,
        settings: ExecutorSettings,
        price_repo: Any,
        order_store: Any,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._price_repo = price_repo
        self._order_store = order_store
        self._codec = PassthroughClientIDCodec()
        self._rules_cache: dict[str, AssetRules] = {}
        self.ws_connected: bool = False
        self._client = httpx.AsyncClient(
            base_url=settings.bybit_rest_url.rstrip("/"),
            transport=PaperGateTransport(
                venue=self.venue.value,
                trading_mode=settings.trading_mode,
                inner=http_transport,
            ),
            timeout=httpx.Timeout(8.0, connect=4.0),
        )

    @property
    def candle_source(self) -> str:
        return self.venue.candle_source

    @property
    def client_ids(self) -> PassthroughClientIDCodec:
        return self._codec

    def _signed_headers(
        self,
        payload_str: str,
        *,
        timestamp_ms: str | None = None,
        recv_window: str = "5000",
    ) -> dict[str, str]:
        ts = timestamp_ms if timestamp_ms is not None else str(int(time.time() * 1000))
        api_key = self._settings.bybit_api_key.get_secret_value()
        secret = self._settings.bybit_api_secret.get_secret_value()
        prehash = f"{ts}{api_key}{recv_window}{payload_str}"
        sign = hmac.new(
            secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return {
            "X-BAPI-API-KEY": api_key,
            "X-BAPI-TIMESTAMP": ts,
            "X-BAPI-RECV-WINDOW": recv_window,
            "X-BAPI-SIGN": sign,
            "Content-Type": "application/json",
        }

    async def connect(self) -> None:
        await self.get_account()
        for sym in ("BTC/USDT", "ETH/USDT"):
            await self.get_asset_rules(sym)

    async def close(self) -> None:
        await self._client.aclose()

    async def get_asset_rules(self, symbol: str) -> AssetRules:
        norm = normalize_symbol(symbol)
        if norm in self._rules_cache:
            return self._rules_cache[norm]
        vendor_sym = norm.replace("/", "")
        resp = await self._client.get(
            "/v5/market/instruments-info", params={"category": "spot", "symbol": vendor_sym}
        )
        resp.raise_for_status()
        data = loads_decimal(resp.text)
        item = data["result"]["list"][0]
        lot = item.get("lotSizeFilter", {})
        pf = item.get("priceFilter", {})
        rules = AssetRules(
            symbol=norm,
            vendor_symbol=vendor_sym,
            tradable=(item.get("status") == "Trading"),
            fractionable=True,
            shortable=False,
            min_order_size=Decimal(str(lot.get("minOrderQty", "0.0001"))),
            min_trade_increment=Decimal(str(lot.get("basePrecision", "0.0001"))),
            price_increment=Decimal(str(pf.get("tickSize", "0.01"))),
            min_notional=Decimal(str(lot.get("minOrderAmt", "5.0"))),
        )
        self._rules_cache[norm] = rules
        return rules

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        if not order.symbol.endswith("/USDT"):
            raise RiskRejectedError(
                "RISK_INVALID",
                f"Bybit Spot Testnet requires /USDT, got {order.symbol}",
            )
        effective_tif = (
            TimeInForce.IOC
            if order.order_type == OrderType.MARKET
            else (
                TimeInForce.GTC
                if order.time_in_force == TimeInForce.DAY
                else order.time_in_force
            )
        )
        rules = await self.get_asset_rules(order.symbol)
        last_price, _ = await self._price_repo.get_last_price(order.symbol, self.candle_source)
        q_qty, q_notional, q_price = quantize_and_validate(
            rules, order.order_type, order.quantity, order.notional, order.limit_price, last_price
        )
        wire_id = self._codec.to_venue(order.client_order_id)

        body: dict[str, str | int] = {
            "category": "spot",
            "symbol": rules.vendor_symbol,
            "side": "Buy" if order.side == Side.BUY else "Sell",
            "orderType": "Market" if order.order_type == OrderType.MARKET else "Limit",
            "timeInForce": effective_tif.value,
            "orderLinkId": wire_id,
            "isLeverage": 0,
        }
        if order.order_type == OrderType.MARKET:
            if q_qty is not None:
                body["qty"] = str(q_qty)
                body["marketUnit"] = "baseCoin"
            elif q_notional is not None:
                body["qty"] = str(q_notional)
                body["marketUnit"] = "quoteCoin"
        else:
            body["qty"] = str(q_qty)
            body["price"] = str(q_price)

        raw_body = json.dumps(body, separators=(",", ":"))
        try:
            resp = await self._client.post(
                "/v5/order/create", content=raw_body, headers=self._signed_headers(raw_body)
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise SubmitInDoubtError(f"Bybit submit timeout/network error: {exc}") from exc

        if resp.status_code >= 500:
            raise SubmitInDoubtError(f"Bybit HTTP {resp.status_code}: {resp.text}")
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        ret_code = int(d.get("retCode", -1))
        ret_msg = str(d.get("retMsg", ""))
        if ret_code != 0:
            if ret_code in (170141, 110072) or "duplicate" in ret_msg.lower():
                raise DuplicateClientOrderError(order.client_order_id)
            if ret_code in (170131, 110007):
                raise RiskRejectedError("RISK_BUYING_POWER", f"Bybit {ret_code}: {ret_msg}")
            raise RiskRejectedError("RISK_INVALID", f"Bybit {ret_code}: {ret_msg}")

        return OrderResponse(
            client_order_id=order.client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(d["result"]["orderId"]),
            status=OrderStatus.NEW,
            accepted_at=datetime.now(UTC),
            effective_tif=effective_tif,
            quantized_qty=q_qty,
            quantized_price=q_price,
        )

    async def cancel_order(self, client_order_id: str, symbol: str | None = None) -> None:
        sym = symbol or await self._order_store.get_symbol_for_client_id(client_order_id)
        if not sym:
            return
        body = {
            "category": "spot",
            "symbol": sym.replace("/", ""),
            "orderLinkId": self._codec.to_venue(client_order_id),
        }
        raw = json.dumps(body, separators=(",", ":"))
        await self._client.post("/v5/order/cancel", content=raw, headers=self._signed_headers(raw))

    async def cancel_all_open_orders(self) -> int:
        raw = json.dumps({"category": "spot"}, separators=(",", ":"))
        resp = await self._client.post(
            "/v5/order/cancel-all", content=raw, headers=self._signed_headers(raw)
        )
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        items = d.get("result", {}).get("list", [])
        return len(items) if isinstance(items, list) else 0

    async def get_order_status(
        self, client_order_id: str, symbol: str | None = None
    ) -> OrderState | None:
        wire_id = self._codec.to_venue(client_order_id)
        status_map = {
            "New": OrderStatus.NEW,
            "PartiallyFilled": OrderStatus.PARTIALLY_FILLED,
            "Filled": OrderStatus.FILLED,
            "Cancelled": OrderStatus.CANCELED,
            "PartiallyFilledCanceled": OrderStatus.CANCELED,
            "Rejected": OrderStatus.REJECTED,
            "Deactivated": OrderStatus.EXPIRED,
        }
        for endpoint in ("/v5/order/realtime", "/v5/order/history"):
            qs = urlencode({"category": "spot", "orderLinkId": wire_id})
            resp = await self._client.get(f"{endpoint}?{qs}", headers=self._signed_headers(qs))
            resp.raise_for_status()
            d = loads_decimal(resp.text)
            rows = d.get("result", {}).get("list", [])
            if rows:
                row = rows[0]
                filled = Decimal(str(row.get("cumExecQty") or "0"))
                avg_px = Decimal(str(row.get("avgPrice") or "0"))
                return OrderState(
                    order_id="",
                    client_order_id=client_order_id,
                    venue_client_id=wire_id,
                    broker_order_id=str(row["orderId"]),
                    signal_id=None,
                    venue=self.venue,
                    symbol=normalize_symbol(str(row["symbol"])),
                    side=Side(str(row["side"]).upper()),
                    order_type=OrderType(str(row["orderType"]).upper()),
                    time_in_force=_parse_bybit_tif(row.get("timeInForce")),
                    status=status_map.get(str(row.get("orderStatus")), OrderStatus.NEW),
                    ordered_qty=Decimal(str(row.get("qty") or "0")) or None,
                    ordered_notional=None,
                    filled_qty=filled,
                    remaining_qty=Decimal(str(row.get("leavesQty") or "0")),
                    avg_fill_price=avg_px,
                )
        return None

    async def get_assets(self) -> list[AssetBalance]:
        for acct_type in ("UNIFIED", "SPOT"):
            qs = urlencode({"accountType": acct_type})
            resp = await self._client.get(
                f"/v5/account/wallet-balance?{qs}", headers=self._signed_headers(qs)
            )
            d = loads_decimal(resp.text)
            if int(d.get("retCode", -1)) == 0:
                coins = (d.get("result", {}).get("list") or [{}])[0].get("coin", [])
                out: list[AssetBalance] = []
                for c in coins:
                    wb = Decimal(str(c.get("walletBalance") or "0"))
                    locked = Decimal(str(c.get("locked") or "0"))
                    if wb > Decimal(0):
                        out.append(
                            AssetBalance(
                                asset=str(c["coin"]),
                                available=max(Decimal(0), wb - locked),
                                locked=locked,
                            )
                        )
                return out
        return []

    async def get_positions(self) -> list[Position]:
        assets = await self.get_assets()
        return await compute_cex_positions(
            self.venue, assets, self._price_repo, self._order_store
        )

    async def get_account(self) -> AccountSummary:
        assets = await self.get_assets()
        return await compute_cex_account_summary(
            self.venue, assets, self._price_repo, self._order_store
        )

    async def list_recent_actions(
        self, limit: int = 10, fills_only: bool = False
    ) -> list[ActionRecord]:
        return await self._order_store.list_recent_actions(
            venue=self.venue, limit=limit, fills_only=fills_only
        )

    def parse_ws_frame(self, raw: str | bytes) -> list[ExecutionReport]:
        """Parse a Bybit private WS frame (order.spot / execution.spot) into ExecutionReports."""
        msg = loads_decimal(raw)
        topic = msg.get("topic", "")
        reports: list[ExecutionReport] = []
        if topic == "order.spot":
            ev_map: dict[
                str,
                tuple[Literal["new", "partial_fill", "fill", "canceled", "expired", "rejected"], OrderStatus],
            ] = {
                "New": ("new", OrderStatus.NEW),
                "PartiallyFilled": ("partial_fill", OrderStatus.PARTIALLY_FILLED),
                "Filled": ("fill", OrderStatus.FILLED),
                "Cancelled": ("canceled", OrderStatus.CANCELED),
                "PartiallyFilledCanceled": ("canceled", OrderStatus.CANCELED),
                "Rejected": ("rejected", OrderStatus.REJECTED),
                "Deactivated": ("expired", OrderStatus.EXPIRED),
            }
            for row in msg.get("data", []):
                if str(row.get("category", "spot")).lower() != "spot":
                    continue
                st_str = str(row.get("orderStatus", ""))
                mapped = ev_map.get(st_str)
                if mapped is None:
                    continue
                ev_name, st = mapped
                wire_id = str(row.get("orderLinkId", ""))
                reports.append(
                    ExecutionReport(
                        event_id=f"byb:ord:{row.get('orderId')}:{st_str}",
                        exec_id=f"{row.get('orderId')}:{st_str}",
                        client_order_id=self._codec.from_venue(wire_id),
                        broker_order_id=str(row.get("orderId", "")),
                        venue=self.venue,
                        symbol=normalize_symbol(str(row.get("symbol", ""))),
                        side=Side(str(row.get("side", "BUY")).upper()),
                        status=st,
                        event=ev_name,
                        last_qty=Decimal(0),
                        last_price=Decimal(str(row.get("avgPrice") or "0")),
                        filled_qty=Decimal(str(row.get("cumExecQty") or "0")),
                        remaining_qty=Decimal(str(row.get("leavesQty") or "0")),
                        avg_fill_price=Decimal(str(row.get("avgPrice") or "0")),
                        fee=Decimal(str(row.get("cumExecFee") or "0")),
                        timestamp=datetime.now(UTC),
                        reason=str(row.get("rejectReason") or ""),
                    )
                )
        elif topic == "execution.spot":
            for row in msg.get("data", []):
                if str(row.get("category", "spot")).lower() != "spot":
                    continue
                wire_id = str(row.get("orderLinkId", ""))
                leaves = Decimal(str(row.get("leavesQty") or "0"))
                is_fill = leaves <= Decimal(0)
                ev_name_exec: Literal["partial_fill", "fill"] = "fill" if is_fill else "partial_fill"
                st_exec = OrderStatus.FILLED if is_fill else OrderStatus.PARTIALLY_FILLED
                last_qty = Decimal(str(row.get("execQty") or "0"))
                last_px = Decimal(str(row.get("execPrice") or "0"))
                reports.append(
                    ExecutionReport(
                        event_id=f"byb:exec:{row.get('execId')}",
                        exec_id=str(row.get("execId", "")),
                        client_order_id=self._codec.from_venue(wire_id),
                        broker_order_id=str(row.get("orderId", "")),
                        venue=self.venue,
                        symbol=normalize_symbol(str(row.get("symbol", ""))),
                        side=Side(str(row.get("side", "BUY")).upper()),
                        status=st_exec,
                        event=ev_name_exec,
                        last_qty=last_qty,
                        last_price=last_px,
                        filled_qty=last_qty,
                        remaining_qty=leaves,
                        avg_fill_price=last_px,
                        fee=Decimal(str(row.get("execFee") or "0")),
                        timestamp=datetime.now(UTC),
                    )
                )
        return reports

    async def stream_order_updates(self) -> AsyncIterator[ExecutionReport]:
        ws_url = validate_ws_url(
            self.venue.value,
            self._settings.trading_mode,
            self._settings.bybit_ws_private_url,
        )
        async with guarded_ws_connect(
            ws_url, self.venue.value, ping_interval=20, ping_timeout=10
        ) as ws:
            expires = int((time.time() + 10) * 1000)
            api_key = self._settings.bybit_api_key.get_secret_value()
            secret = self._settings.bybit_api_secret.get_secret_value()
            sig = hmac.new(
                secret.encode("utf-8"), f"GET/realtime{expires}".encode(), hashlib.sha256
            ).hexdigest()
            await ws.send(json.dumps({"op": "auth", "args": [api_key, expires, sig]}))
            await ws.send(
                json.dumps({"op": "subscribe", "args": ["order.spot", "execution.spot"]})
            )
            self.ws_connected = True
            try:
                async for raw in ws:
                    for report in self.parse_ws_frame(raw):
                        yield report
            finally:
                self.ws_connected = False

    async def probe_signed_rest(self) -> ProbeResult:
        t0 = time.monotonic()
        try:
            qs = urlencode({"accountType": "UNIFIED"})
            resp = await self._client.get(
                f"/v5/account/wallet-balance?{qs}", headers=self._signed_headers(qs)
            )
            ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code in (403, 451):
                err = classify_http_failure(resp.status_code, resp.text)
                return ProbeResult(
                    venue=self.venue.value, probe="rest_signed", ok=False, ms=ms, error=err.value
                )
            d = loads_decimal(resp.text)
            ok = int(d.get("retCode", -1)) == 0
            return ProbeResult(
                venue=self.venue.value,
                probe="rest_signed",
                ok=ok,
                ms=ms,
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
                self._settings.bybit_ws_private_url,
            )
            async with asyncio.timeout(8.0):
                async with guarded_ws_connect(ws_url, self.venue.value) as ws:
                    expires = int((time.time() + 10) * 1000)
                    api_key = self._settings.bybit_api_key.get_secret_value()
                    secret = self._settings.bybit_api_secret.get_secret_value()
                    sig = hmac.new(
                        secret.encode("utf-8"),
                        f"GET/realtime{expires}".encode(),
                        hashlib.sha256,
                    ).hexdigest()
                    await ws.send(json.dumps({"op": "auth", "args": [api_key, expires, sig]}))
                    ack = loads_decimal(await ws.recv())
                    ok = bool(ack.get("success", False))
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
