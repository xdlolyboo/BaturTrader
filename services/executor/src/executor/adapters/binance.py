"""Binance Spot Testnet trading adapter (binance_testnet)."""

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


class BinanceTestnetAdapter:
    """Binance Spot Testnet REST + User-Data WebSocket adapter."""

    venue: Venue = Venue.BINANCE_TESTNET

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
            base_url=settings.binance_rest_url.rstrip("/"),
            transport=PaperGateTransport(
                venue=self.venue.value,
                trading_mode=settings.trading_mode,
                inner=http_transport,
            ),
            headers={"X-MBX-APIKEY": settings.binance_api_key.get_secret_value()},
            timeout=httpx.Timeout(8.0, connect=4.0),
        )

    @property
    def candle_source(self) -> str:
        return self.venue.candle_source

    @property
    def client_ids(self) -> PassthroughClientIDCodec:
        return self._codec

    def _sign_params(self, params: dict[str, str | int]) -> str:
        signed = dict(params)
        signed.setdefault("timestamp", int(time.time() * 1000))
        signed.setdefault("recvWindow", 5000)
        query = urlencode(signed)
        sig = hmac.new(
            self._settings.binance_api_secret.get_secret_value().encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{query}&signature={sig}"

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
        resp = await self._client.get("/v3/exchangeInfo", params={"symbol": vendor_sym})
        resp.raise_for_status()
        data = loads_decimal(resp.text)
        info = data["symbols"][0]
        filters = {f["filterType"]: f for f in info.get("filters", [])}
        lot = filters.get("LOT_SIZE", {})
        price_f = filters.get("PRICE_FILTER", {})
        notional_f = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL", {})
        rules = AssetRules(
            symbol=norm,
            vendor_symbol=vendor_sym,
            tradable=(
                info.get("status") == "TRADING" and info.get("isSpotTradingAllowed", True)
            ),
            fractionable=True,
            shortable=False,
            min_order_size=Decimal(str(lot.get("minQty", "0.00001"))),
            min_trade_increment=Decimal(str(lot.get("stepSize", "0.00001"))),
            price_increment=Decimal(str(price_f.get("tickSize", "0.01"))),
            min_notional=Decimal(str(notional_f.get("minNotional", "5.0"))),
        )
        self._rules_cache[norm] = rules
        return rules

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        if not order.symbol.endswith("/USDT"):
            raise RiskRejectedError(
                "RISK_INVALID",
                f"Binance Spot Testnet requires /USDT, got {order.symbol}",
            )
        effective_tif = (
            TimeInForce.GTC if order.time_in_force == TimeInForce.DAY else order.time_in_force
        )
        rules = await self.get_asset_rules(order.symbol)
        last_price, _ = await self._price_repo.get_last_price(order.symbol, self.candle_source)
        q_qty, q_notional, q_price = quantize_and_validate(
            rules, order.order_type, order.quantity, order.notional, order.limit_price, last_price
        )
        wire_id = self._codec.to_venue(order.client_order_id)

        params: dict[str, str | int] = {
            "symbol": rules.vendor_symbol,
            "side": order.side.value,
            "type": order.order_type.value,
            "newClientOrderId": wire_id,
            "newOrderRespType": "FULL",
        }
        if order.order_type == OrderType.LIMIT:
            params["timeInForce"] = effective_tif.value
            params["quantity"] = str(q_qty)
            params["price"] = str(q_price)
        elif q_qty is not None:
            params["quantity"] = str(q_qty)
        elif q_notional is not None:
            params["quoteOrderQty"] = str(q_notional)

        signed_qs = self._sign_params(params)
        try:
            resp = await self._client.post(f"/v3/order?{signed_qs}")
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise SubmitInDoubtError(f"Binance submit timeout/network error: {exc}") from exc

        if resp.status_code >= 500:
            raise SubmitInDoubtError(f"Binance HTTP {resp.status_code}: {resp.text}")
        if resp.status_code in (400, 422):
            err = loads_decimal(resp.text) if resp.text else {}
            code = err.get("code")
            msg = str(err.get("msg", ""))
            if "duplicate" in msg.lower():
                raise DuplicateClientOrderError(order.client_order_id)
            if code in (-2010, -1013):
                raise RiskRejectedError("RISK_BUYING_POWER", f"Binance {code}: {msg}")
            raise RiskRejectedError("RISK_INVALID", f"Binance {code}: {msg}")
        resp.raise_for_status()

        d = loads_decimal(resp.text)
        status_map = {
            "NEW": OrderStatus.NEW,
            "PARTIALLY_FILLED": OrderStatus.PARTIALLY_FILLED,
            "FILLED": OrderStatus.FILLED,
            "CANCELED": OrderStatus.CANCELED,
            "EXPIRED": OrderStatus.EXPIRED,
            "REJECTED": OrderStatus.REJECTED,
        }
        return OrderResponse(
            client_order_id=order.client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(d["orderId"]),
            status=status_map.get(str(d.get("status", "NEW")), OrderStatus.NEW),
            accepted_at=datetime.now(UTC),
            effective_tif=effective_tif,
            quantized_qty=q_qty,
            quantized_price=q_price,
        )

    async def cancel_order(self, client_order_id: str, symbol: str | None = None) -> None:
        sym = symbol or await self._order_store.get_symbol_for_client_id(client_order_id)
        if not sym:
            return
        wire_id = self._codec.to_venue(client_order_id)
        qs = self._sign_params({"symbol": sym.replace("/", ""), "origClientOrderId": wire_id})
        resp = await self._client.delete(f"/v3/order?{qs}")
        if resp.status_code not in (200, 400):
            resp.raise_for_status()

    async def cancel_all_open_orders(self) -> int:
        canceled = 0
        for sym in ("BTCUSDT", "ETHUSDT"):
            qs = self._sign_params({"symbol": sym})
            resp = await self._client.delete(f"/v3/openOrders?{qs}")
            if resp.status_code == 200:
                items = loads_decimal(resp.text) if resp.text else []
                canceled += len(items) if isinstance(items, list) else 0
        return canceled

    async def get_order_status(
        self, client_order_id: str, symbol: str | None = None
    ) -> OrderState | None:
        sym = symbol or await self._order_store.get_symbol_for_client_id(client_order_id)
        if not sym:
            return None
        wire_id = self._codec.to_venue(client_order_id)
        qs = self._sign_params({"symbol": sym.replace("/", ""), "origClientOrderId": wire_id})
        resp = await self._client.get(f"/v3/order?{qs}")
        if resp.status_code in (400, 404):
            return None
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        exec_qty = Decimal(str(d.get("executedQty") or "0"))
        cum_quote = Decimal(str(d.get("cummulativeQuoteQty") or "0"))
        orig_qty = Decimal(str(d.get("origQty") or "0"))
        avg_px = (cum_quote / exec_qty) if exec_qty > Decimal(0) else Decimal(0)
        status_map = {
            "NEW": OrderStatus.NEW,
            "PARTIALLY_FILLED": OrderStatus.PARTIALLY_FILLED,
            "FILLED": OrderStatus.FILLED,
            "CANCELED": OrderStatus.CANCELED,
            "EXPIRED": OrderStatus.EXPIRED,
            "REJECTED": OrderStatus.REJECTED,
        }
        return OrderState(
            order_id="",
            client_order_id=client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(d["orderId"]),
            signal_id=None,
            venue=self.venue,
            symbol=normalize_symbol(str(d["symbol"])),
            side=Side(str(d["side"]).upper()),
            order_type=OrderType(str(d["type"]).upper()),
            time_in_force=TimeInForce(str(d.get("timeInForce") or "GTC").upper()),
            status=status_map.get(str(d["status"]).upper(), OrderStatus.NEW),
            ordered_qty=orig_qty if orig_qty > Decimal(0) else None,
            ordered_notional=Decimal(str(d.get("origQuoteOrderQty") or "0")) or None,
            filled_qty=exec_qty,
            remaining_qty=(
                max(Decimal(0), orig_qty - exec_qty)
                if orig_qty > Decimal(0)
                else Decimal(0)
            ),
            avg_fill_price=avg_px,
        )

    async def get_assets(self) -> list[AssetBalance]:
        qs = self._sign_params({})
        resp = await self._client.get(f"/v3/account?{qs}")
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        out: list[AssetBalance] = []
        for b in d.get("balances", []):
            free = Decimal(str(b["free"]))
            locked = Decimal(str(b["locked"]))
            if free + locked > Decimal(0):
                out.append(AssetBalance(asset=str(b["asset"]), available=free, locked=locked))
        return out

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

    def parse_ws_frame(self, raw: str | bytes) -> ExecutionReport | None:
        """Parse a single Binance executionReport WebSocket frame into ExecutionReport."""
        msg = loads_decimal(raw)
        if isinstance(msg, dict) and isinstance(msg.get("event"), dict):
            msg = msg["event"]
        if not isinstance(msg, dict) or msg.get("e") != "executionReport":
            return None
        exec_type = str(msg.get("x", ""))
        ord_status = str(msg.get("X", ""))
        wire_id = str(msg.get("c") or msg.get("C") or "")
        ev_map: dict[
            tuple[str, str],
            tuple[Literal["new", "partial_fill", "fill", "canceled", "expired", "rejected"], OrderStatus],
        ] = {
            ("NEW", "NEW"): ("new", OrderStatus.NEW),
            ("TRADE", "PARTIALLY_FILLED"): ("partial_fill", OrderStatus.PARTIALLY_FILLED),
            ("TRADE", "FILLED"): ("fill", OrderStatus.FILLED),
            ("CANCELED", "CANCELED"): ("canceled", OrderStatus.CANCELED),
            ("EXPIRED", "EXPIRED"): ("expired", OrderStatus.EXPIRED),
            ("REJECTED", "REJECTED"): ("rejected", OrderStatus.REJECTED),
        }
        mapped = ev_map.get((exec_type, ord_status))
        if not mapped:
            return None
        ev_name, st = mapped
        exec_qty = Decimal(str(msg.get("z") or "0"))
        cum_quote = Decimal(str(msg.get("Z") or "0"))
        orig_qty = Decimal(str(msg.get("q") or "0"))
        remaining = max(Decimal(0), orig_qty - exec_qty) if orig_qty > Decimal(0) else Decimal(0)
        trade_id = int(msg.get("t", -1))
        exec_id = str(trade_id) if trade_id >= 0 else f"{msg.get('i')}:{ord_status}"
        return ExecutionReport(
            event_id=f"bin:{msg.get('i')}:{trade_id}:{msg.get('E')}",
            exec_id=exec_id,
            client_order_id=self._codec.from_venue(wire_id),
            broker_order_id=str(msg.get("i", "")),
            venue=self.venue,
            symbol=normalize_symbol(str(msg.get("s", ""))),
            side=Side(str(msg.get("S", "BUY")).upper()),
            status=st,
            event=ev_name,
            last_qty=Decimal(str(msg.get("l") or "0")),
            last_price=Decimal(str(msg.get("L") or "0")),
            filled_qty=exec_qty,
            remaining_qty=remaining,
            avg_fill_price=(cum_quote / exec_qty) if exec_qty > Decimal(0) else Decimal(0),
            fee=Decimal(str(msg.get("n") or "0")),
            timestamp=datetime.now(UTC),
            reason=str(msg.get("r") or ""),
        )

    def _build_ws_api_subscribe_payload(self, req_id: str) -> dict[str, Any]:
        ts = int(time.time() * 1000)
        api_key = self._settings.binance_api_key.get_secret_value()
        query = urlencode({"apiKey": api_key, "timestamp": ts})
        sig = hmac.new(
            self._settings.binance_api_secret.get_secret_value().encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return {
            "id": req_id,
            "method": "userDataStream.subscribe.signature",
            "params": {
                "apiKey": api_key,
                "timestamp": ts,
                "signature": sig,
            },
        }

    async def stream_order_updates(self) -> AsyncIterator[ExecutionReport]:
        ws_url = validate_ws_url(
            self.venue.value,
            self._settings.trading_mode,
            self._settings.binance_ws_api_url,
        )
        async with guarded_ws_connect(
            ws_url, self.venue.value, ping_interval=20, ping_timeout=10
        ) as ws:
            await ws.send(json.dumps(self._build_ws_api_subscribe_payload("sub-uds")))
            ack_raw = await asyncio.wait_for(ws.recv(), timeout=8.0)
            ack = loads_decimal(ack_raw)
            if not isinstance(ack, dict) or int(ack.get("status", 0)) != 200:
                raise RuntimeError(f"binance userDataStream subscribe failed: {ack!r}")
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
            qs = self._sign_params({})
            resp = await self._client.get(f"/v3/account?{qs}")
            ms = int((time.monotonic() - t0) * 1000)
            if 200 <= resp.status_code < 300 and "restricted location" not in resp.text.lower():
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
            async with asyncio.timeout(8.0):
                ws_url = validate_ws_url(
                    self.venue.value,
                    self._settings.trading_mode,
                    self._settings.binance_ws_api_url,
                )
                async with guarded_ws_connect(ws_url, self.venue.value) as ws:
                    await ws.send(json.dumps(self._build_ws_api_subscribe_payload("probe-uds")))
                    ack_raw = await ws.recv()
                    ack = loads_decimal(ack_raw)
                    ms = int((time.monotonic() - t0) * 1000)
                    if isinstance(ack, dict) and int(ack.get("status", 0)) == 200:
                        return ProbeResult(
                            venue=self.venue.value,
                            probe="ws_private",
                            ok=True,
                            ms=ms,
                            error=ErrorCategory.NONE.value,
                        )
                    return ProbeResult(
                        venue=self.venue.value,
                        probe="ws_private",
                        ok=False,
                        ms=ms,
                        error=ErrorCategory.AUTH.value,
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
