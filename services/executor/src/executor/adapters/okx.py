"""OKX Demo V5 trading adapter (okx_demo) with mandatory x-simulated-trading: 1."""

from __future__ import annotations

import asyncio
import base64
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
    OkxClientIDCodec,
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


class OkxDemoAdapter:
    """OKX Demo V5 Spot Cash REST + Private WebSocket adapter."""

    venue: Venue = Venue.OKX_DEMO

    def __init__(
        self,
        settings: ExecutorSettings,
        price_repo: Any,
        order_store: Any,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if settings.okx_simulated_trading != "1":
            raise RuntimeError("OKX_SIMULATED_TRADING=1 is mandatory for OkxDemoAdapter")
        self._settings = settings
        self._price_repo = price_repo
        self._order_store = order_store
        self._codec = OkxClientIDCodec()
        self._rules_cache: dict[str, AssetRules] = {}
        self.ws_connected: bool = False
        self._client = httpx.AsyncClient(
            base_url=settings.okx_rest_url.rstrip("/"),
            transport=PaperGateTransport(
                venue=self.venue.value,
                trading_mode=settings.trading_mode,
                okx_simulated_trading=settings.okx_simulated_trading,
                inner=http_transport,
            ),
            timeout=httpx.Timeout(8.0, connect=4.0),
        )

    @property
    def candle_source(self) -> str:
        return self.venue.candle_source

    @property
    def client_ids(self) -> OkxClientIDCodec:
        return self._codec

    def _signed_headers(
        self,
        method: str,
        request_path: str,
        body: str = "",
        *,
        timestamp: str | None = None,
    ) -> dict[str, str]:
        ts = (
            timestamp
            if timestamp is not None
            else datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )
        secret = self._settings.okx_api_secret.get_secret_value()
        prehash = f"{ts}{method.upper()}{request_path}{body}"
        digest = hmac.new(secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256).digest()
        sign = base64.b64encode(digest).decode("ascii")
        return {
            "OK-ACCESS-KEY": self._settings.okx_api_key.get_secret_value(),
            "OK-ACCESS-SIGN": sign,
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self._settings.okx_api_passphrase.get_secret_value(),
            "x-simulated-trading": "1",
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
        inst_id = norm.replace("/", "-")
        path = f"/api/v5/public/instruments?{urlencode({'instType': 'SPOT', 'instId': inst_id})}"
        resp = await self._client.get(path, headers={"x-simulated-trading": "1"})
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        item = d["data"][0]
        rules = AssetRules(
            symbol=norm,
            vendor_symbol=inst_id,
            tradable=(item.get("state") == "live"),
            fractionable=True,
            shortable=False,
            min_order_size=Decimal(str(item.get("minSz", "0.0001"))),
            min_trade_increment=Decimal(str(item.get("lotSz", "0.00001"))),
            price_increment=Decimal(str(item.get("tickSz", "0.1"))),
            min_notional=Decimal("5.0"),
        )
        self._rules_cache[norm] = rules
        return rules

    async def submit_order(self, order: OrderRequest) -> OrderResponse:
        if not order.symbol.endswith("/USDT"):
            raise RiskRejectedError(
                "RISK_INVALID", f"OKX Demo Spot requires /USDT, got {order.symbol}"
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
        self._codec.register_mapping(order.client_order_id, wire_id)

        ord_type_map = {
            (OrderType.MARKET, TimeInForce.GTC): "market",
            (OrderType.MARKET, TimeInForce.IOC): "market",
            (OrderType.LIMIT, TimeInForce.GTC): "limit",
            (OrderType.LIMIT, TimeInForce.IOC): "ioc",
            (OrderType.LIMIT, TimeInForce.FOK): "fok",
        }
        okx_ord_type = ord_type_map.get((order.order_type, effective_tif), "market")
        payload: dict[str, str] = {
            "instId": rules.vendor_symbol,
            "tdMode": "cash",
            "clOrdId": wire_id,
            "side": order.side.value.lower(),
            "ordType": okx_ord_type,
        }
        if order.order_type == OrderType.MARKET:
            if q_qty is not None:
                payload["sz"] = str(q_qty)
                payload["tgtCcy"] = "base_ccy"
            elif q_notional is not None:
                payload["sz"] = str(q_notional)
                payload["tgtCcy"] = "quote_ccy"
        else:
            payload["sz"] = str(q_qty)
            payload["px"] = str(q_price)

        raw_body = json.dumps(payload, separators=(",", ":"))
        path = "/api/v5/trade/order"
        try:
            resp = await self._client.post(
                path, content=raw_body, headers=self._signed_headers("POST", path, raw_body)
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise SubmitInDoubtError(f"OKX submit timeout/network error: {exc}") from exc

        if resp.status_code >= 500:
            raise SubmitInDoubtError(f"OKX HTTP {resp.status_code}: {resp.text}")
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        row = (d.get("data") or [{}])[0]
        s_code = str(row.get("sCode", d.get("code", "0")))
        s_msg = str(row.get("sMsg") or d.get("msg") or "")
        if str(d.get("code")) != "0" or s_code != "0":
            if s_code == "51016" or "already exists" in s_msg.lower():
                raise DuplicateClientOrderError(order.client_order_id)
            if s_code in ("51008", "51004"):
                raise RiskRejectedError("RISK_BUYING_POWER", f"OKX {s_code}: {s_msg}")
            raise RiskRejectedError("RISK_INVALID", f"OKX {s_code}: {s_msg}")

        return OrderResponse(
            client_order_id=order.client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(row["ordId"]),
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
            "instId": sym.replace("/", "-"),
            "clOrdId": self._codec.to_venue(client_order_id),
        }
        raw = json.dumps(body, separators=(",", ":"))
        path = "/api/v5/trade/cancel-order"
        await self._client.post(path, content=raw, headers=self._signed_headers("POST", path, raw))

    async def cancel_all_open_orders(self) -> int:
        path = "/api/v5/trade/orders-pending?instType=SPOT"
        resp = await self._client.get(path, headers=self._signed_headers("GET", path))
        resp.raise_for_status()
        rows = loads_decimal(resp.text).get("data", [])
        canceled = 0
        for row in rows:
            c_body = json.dumps(
                {"instId": row["instId"], "ordId": row["ordId"]}, separators=(",", ":")
            )
            c_path = "/api/v5/trade/cancel-order"
            c_resp = await self._client.post(
                c_path, content=c_body, headers=self._signed_headers("POST", c_path, c_body)
            )
            if c_resp.status_code == 200 and str(loads_decimal(c_resp.text).get("code")) == "0":
                canceled += 1
        return canceled

    async def get_order_status(
        self, client_order_id: str, symbol: str | None = None
    ) -> OrderState | None:
        sym = symbol or await self._order_store.get_symbol_for_client_id(client_order_id)
        if not sym:
            return None
        wire_id = self._codec.to_venue(client_order_id)
        qs = urlencode({"instId": sym.replace("/", "-"), "clOrdId": wire_id})
        path = f"/api/v5/trade/order?{qs}"
        resp = await self._client.get(path, headers=self._signed_headers("GET", path))
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        rows = d.get("data", [])
        if not rows:
            return None
        row = rows[0]
        state_map = {
            "live": OrderStatus.NEW,
            "partially_filled": OrderStatus.PARTIALLY_FILLED,
            "filled": OrderStatus.FILLED,
            "canceled": OrderStatus.CANCELED,
            "mmp_canceled": OrderStatus.CANCELED,
            "expired": OrderStatus.EXPIRED,
        }
        filled = Decimal(str(row.get("accFillSz") or "0"))
        avg_px = Decimal(str(row.get("avgPx") or "0"))
        ordered_qty = (
            Decimal(str(row.get("sz") or "0")) if row.get("tgtCcy") != "quote_ccy" else None
        )
        remaining = (
            max(Decimal(0), ordered_qty - filled)
            if ordered_qty is not None and ordered_qty > Decimal(0)
            else Decimal(0)
        )
        return OrderState(
            order_id="",
            client_order_id=client_order_id,
            venue_client_id=wire_id,
            broker_order_id=str(row["ordId"]),
            signal_id=None,
            venue=self.venue,
            symbol=normalize_symbol(str(row["instId"])),
            side=Side(str(row["side"]).upper()),
            order_type=OrderType.MARKET if row.get("ordType") == "market" else OrderType.LIMIT,
            time_in_force=TimeInForce.GTC,
            status=state_map.get(str(row.get("state")), OrderStatus.NEW),
            ordered_qty=ordered_qty,
            ordered_notional=(
                Decimal(str(row.get("sz") or "0"))
                if row.get("tgtCcy") == "quote_ccy"
                else None
            ),
            filled_qty=filled,
            remaining_qty=remaining,
            avg_fill_price=avg_px,
        )

    async def get_assets(self) -> list[AssetBalance]:
        path = "/api/v5/account/balance"
        resp = await self._client.get(path, headers=self._signed_headers("GET", path))
        resp.raise_for_status()
        d = loads_decimal(resp.text)
        details = (d.get("data") or [{}])[0].get("details", [])
        out: list[AssetBalance] = []
        for item in details:
            avail = Decimal(str(item.get("availBal") or "0"))
            frozen = Decimal(str(item.get("frozenBal") or "0"))
            if avail + frozen > Decimal(0):
                out.append(AssetBalance(asset=str(item["ccy"]), available=avail, locked=frozen))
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

    def parse_ws_frame(self, raw: str | bytes) -> list[ExecutionReport]:
        """Parse an OKX private WS orders/fills frame into ExecutionReports."""
        msg = loads_decimal(raw)
        channel = msg.get("arg", {}).get("channel")
        if channel != "orders":
            return []
        ev_map: dict[
            str,
            tuple[Literal["new", "partial_fill", "fill", "canceled", "expired", "rejected"], OrderStatus],
        ] = {
            "live": ("new", OrderStatus.NEW),
            "partially_filled": ("partial_fill", OrderStatus.PARTIALLY_FILLED),
            "filled": ("fill", OrderStatus.FILLED),
            "canceled": ("canceled", OrderStatus.CANCELED),
            "mmp_canceled": ("canceled", OrderStatus.CANCELED),
            "expired": ("expired", OrderStatus.EXPIRED),
        }
        reports: list[ExecutionReport] = []
        for row in msg.get("data", []):
            if row.get("instType") != "SPOT":
                continue
            state_str = str(row.get("state", ""))
            mapped = ev_map.get(state_str)
            if mapped is None:
                continue
            ev_name, st = mapped
            wire_id = str(row.get("clOrdId", ""))
            ordered_sz = (
                Decimal(str(row["sz"]))
                if row.get("sz") and row.get("tgtCcy") != "quote_ccy"
                else Decimal(0)
            )
            acc_fill = Decimal(str(row.get("accFillSz") or "0"))
            remaining = (
                max(Decimal(0), ordered_sz - acc_fill)
                if ordered_sz > Decimal(0)
                else Decimal(0)
            )
            reports.append(
                ExecutionReport(
                    event_id=f"okx:{row.get('ordId')}:{row.get('tradeId')}:{row.get('uTime')}",
                    exec_id=str(
                        row.get("tradeId")
                        or row.get("billId")
                        or f"{row.get('ordId')}:{state_str}"
                    ),
                    client_order_id=self._codec.from_venue(wire_id),
                    broker_order_id=str(row.get("ordId", "")),
                    venue=self.venue,
                    symbol=normalize_symbol(str(row.get("instId", ""))),
                    side=Side(str(row.get("side", "BUY")).upper()),
                    status=st,
                    event=ev_name,
                    last_qty=Decimal(str(row.get("fillSz") or "0")),
                    last_price=Decimal(str(row.get("fillPx") or "0")),
                    filled_qty=acc_fill,
                    remaining_qty=remaining,
                    avg_fill_price=Decimal(str(row.get("avgPx") or "0")),
                    fee=abs(Decimal(str(row.get("fillFee") or row.get("fee") or "0"))),
                    timestamp=datetime.now(UTC),
                )
            )
        return reports

    async def stream_order_updates(self) -> AsyncIterator[ExecutionReport]:
        ws_url = validate_ws_url(
            self.venue.value,
            self._settings.trading_mode,
            self._settings.okx_ws_private_url,
            okx_simulated_trading=self._settings.okx_simulated_trading,
        )
        async with guarded_ws_connect(
            ws_url,
            self.venue.value,
            require_okx_simulated_env=True,
            ping_interval=20,
            ping_timeout=10,
        ) as ws:
            ts = str(int(time.time()))
            secret = self._settings.okx_api_secret.get_secret_value()
            digest = hmac.new(
                secret.encode("utf-8"), f"{ts}GET/users/self/verify".encode(), hashlib.sha256
            ).digest()
            sign = base64.b64encode(digest).decode("ascii")
            await ws.send(
                json.dumps(
                    {
                        "op": "login",
                        "args": [
                            {
                                "apiKey": self._settings.okx_api_key.get_secret_value(),
                                "passphrase": self._settings.okx_api_passphrase.get_secret_value(),
                                "timestamp": ts,
                                "sign": sign,
                            }
                        ],
                    }
                )
            )
            await ws.send(
                json.dumps(
                    {
                        "op": "subscribe",
                        "args": [
                            {"channel": "orders", "instType": "SPOT"},
                            {"channel": "fills", "instType": "SPOT"},
                        ],
                    }
                )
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
            if self._settings.okx_simulated_trading != "1":
                return ProbeResult(
                    venue=self.venue.value,
                    probe="rest_signed",
                    ok=False,
                    ms=0,
                    error=ErrorCategory.AUTH.value,
                )
            path = "/api/v5/account/balance"
            resp = await self._client.get(path, headers=self._signed_headers("GET", path))
            ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code >= 400:
                err = classify_http_failure(resp.status_code, resp.text)
                return ProbeResult(
                    venue=self.venue.value, probe="rest_signed", ok=False, ms=ms, error=err.value
                )
            d = loads_decimal(resp.text)
            ok = str(d.get("code")) == "0"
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
                self._settings.okx_ws_private_url,
                okx_simulated_trading=self._settings.okx_simulated_trading,
            )
            async with asyncio.timeout(8.0):
                async with guarded_ws_connect(
                    ws_url, self.venue.value, require_okx_simulated_env=True
                ) as ws:
                    ts = str(int(time.time()))
                    secret = self._settings.okx_api_secret.get_secret_value()
                    digest = hmac.new(
                        secret.encode("utf-8"),
                        f"{ts}GET/users/self/verify".encode(),
                        hashlib.sha256,
                    ).digest()
                    sign = base64.b64encode(digest).decode("ascii")
                    await ws.send(
                        json.dumps(
                            {
                                "op": "login",
                                "args": [
                                    {
                                        "apiKey": self._settings.okx_api_key.get_secret_value(),
                                        "passphrase": (
                                            self._settings.okx_api_passphrase.get_secret_value()
                                        ),
                                        "timestamp": ts,
                                        "sign": sign,
                                    }
                                ],
                            }
                        )
                    )
                    ack = loads_decimal(await ws.recv())
                    ok = ack.get("event") == "login" and str(ack.get("code")) == "0"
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
