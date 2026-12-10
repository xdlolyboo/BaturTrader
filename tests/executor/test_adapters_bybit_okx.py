"""Offline tests for BybitTestnetAdapter, OkxDemoAdapter, and OKX clOrdId codec."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from decimal import Decimal

import httpx
import pytest
import respx
from conftest import InMemoryOrderStore, InMemoryPriceRepository, make_order_request, make_settings

from common.paper_gate import PaperGateViolationError, validate_ws_url
from executor.adapters.bybit import BybitTestnetAdapter
from executor.adapters.okx import OkxDemoAdapter
from executor.domain import (
    DuplicateClientOrderError,
    OkxClientIDCodec,
    OrderStatus,
    OrderType,
    Side,
    TimeInForce,
    Venue,
    build_flatten_client_order_id,
)


def test_bybit_v5_hmac_sha256_vector() -> None:
    settings = make_settings(
        Venue.BYBIT_TESTNET,
        BYBIT_API_KEY="bybit-test-key",
        BYBIT_API_SECRET="bybit-test-secret",
    )
    adapter = BybitTestnetAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.BYBIT_TESTNET)
    )
    raw_body = '{"category":"spot","symbol":"BTCUSDT"}'
    headers = adapter._signed_headers(raw_body, timestamp_ms="1700000000000", recv_window="5000")
    expected_prehash = f"1700000000000bybit-test-key5000{raw_body}"
    expected_sig = hmac.new(
        b"bybit-test-secret", expected_prehash.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    assert headers["X-BAPI-API-KEY"] == "bybit-test-key"
    assert headers["X-BAPI-TIMESTAMP"] == "1700000000000"
    assert headers["X-BAPI-RECV-WINDOW"] == "5000"
    assert headers["X-BAPI-SIGN"] == expected_sig


async def test_bybit_spot_lock_market_ioc_coercion_and_demo_host_blocked() -> None:
    settings = make_settings(Venue.BYBIT_TESTNET)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USDT", "BYBIT", Decimal(60000))
    order_store = InMemoryOrderStore(Venue.BYBIT_TESTNET)
    adapter = BybitTestnetAdapter(settings, price_repo, order_store)

    with respx.mock(assert_all_called=False) as router:
        router.get("https://api-testnet.bybit.com/v5/market/instruments-info").mock(
            return_value=httpx.Response(
                200,
                json={
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "status": "Trading",
                                "lotSizeFilter": {
                                    "minOrderQty": "0.0001",
                                    "basePrecision": "0.0001",
                                    "minOrderAmt": "5.0",
                                },
                                "priceFilter": {"tickSize": "0.01"},
                            }
                        ]
                    },
                },
            )
        )
        post_route = router.post("https://api-testnet.bybit.com/v5/order/create").mock(
            return_value=httpx.Response(
                200, json={"retCode": 0, "retMsg": "OK", "result": {"orderId": "byb-1"}}
            )
        )

        req = make_order_request(
            venue=Venue.BYBIT_TESTNET,
            symbol="BTC/USDT",
            side=Side.BUY,
            order_type=OrderType.MARKET,
            quantity=None,
            notional=Decimal("250.00"),
            limit_price=None,
            time_in_force=TimeInForce.GTC,
        )
        resp = await adapter.submit_order(req)
        assert resp.broker_order_id == "byb-1"
        assert resp.effective_tif == TimeInForce.IOC
        sent = json.loads(post_route.calls[0].request.content)
        assert sent["category"] == "spot"
        assert sent["isLeverage"] == 0
        assert sent["timeInForce"] == "IOC"
        assert sent["marketUnit"] == "quoteCoin"

        # Duplicate orderLinkId
        router.post("https://api-testnet.bybit.com/v5/order/create").mock(
            return_value=httpx.Response(
                200, json={"retCode": 170141, "retMsg": "Duplicate orderLinkId"}
            )
        )
        with pytest.raises(DuplicateClientOrderError):
            await adapter.submit_order(req)

        # api-demo.bybit.com and api.bybit.com blocked
        with pytest.raises(PaperGateViolationError):
            await adapter._client.get("https://api-demo.bybit.com/v5/market/time")
        with pytest.raises(PaperGateViolationError):
            await adapter._client.get("https://api.bybit.com/v5/market/time")

    await adapter.close()


def test_bybit_ws_order_and_execution_frames() -> None:
    settings = make_settings(Venue.BYBIT_TESTNET)
    adapter = BybitTestnetAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.BYBIT_TESTNET)
    )
    frame = json.dumps(
        {
            "topic": "execution.spot",
            "data": [
                {
                    "category": "spot",
                    "symbol": "BTCUSDT",
                    "orderId": "byb-ord-7",
                    "orderLinkId": "3d2c9f10-6a11-5c22-9e44-cccccccccccc",
                    "side": "Sell",
                    "execId": "byb-exec-77",
                    "execQty": "0.25",
                    "execPrice": "62000.50",
                    "execFee": "0.15",
                    "leavesQty": "0",
                }
            ],
        }
    )
    reports = adapter.parse_ws_frame(frame)
    assert len(reports) == 1
    assert reports[0].status == OrderStatus.FILLED
    assert reports[0].exec_id == "byb-exec-77"
    assert reports[0].last_qty == Decimal("0.25")
    assert reports[0].last_price == Decimal("62000.50")


def test_okx_clordid_lossless_codec_round_trip() -> None:
    codec = OkxClientIDCodec()

    # 1. Strategy UUIDv5 -> 32 hex chars -> lossless back to UUID
    uuid_canon = "3d2c9f10-6a11-5c22-9e44-aaaaaaaaaaaa"
    wire_uuid = codec.to_venue(uuid_canon)
    assert wire_uuid == "3d2c9f106a115c229e44aaaaaaaaaaaa"
    assert len(wire_uuid) == 32
    assert wire_uuid.isalnum()

    fresh_codec = OkxClientIDCodec()  # Even without in-memory cache (process restart)
    assert fresh_codec.from_venue(wire_uuid) == uuid_canon

    # 2. Flatten ID kill_{slug}_{8hex}_okx -> <= 32 alnum chars -> lossless inverse
    flatten_canon = build_flatten_client_order_id("BTC/USDT", "8f3c1a2e-4b55-4444-9999-000000000001", Venue.OKX_DEMO)
    assert flatten_canon == "kill_btcusdt_8f3c1a2e_okx"
    wire_flatten = codec.to_venue(flatten_canon)
    assert wire_flatten == "killbtcusdt8f3c1a2eokx"
    assert len(wire_flatten) <= 32
    assert wire_flatten.isalnum()
    assert fresh_codec.from_venue(wire_flatten) == flatten_canon


def test_okx_base64_hmac_sha256_and_simulated_guard() -> None:
    settings = make_settings(
        Venue.OKX_DEMO,
        OKX_API_KEY="okx-test-key",
        OKX_API_SECRET="okx-test-secret",
        OKX_API_PASSPHRASE="okx-test-pass",
        OKX_SIMULATED_TRADING="1",
    )
    adapter = OkxDemoAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.OKX_DEMO)
    )
    headers = adapter._signed_headers(
        "POST", "/api/v5/trade/order", '{"instId":"BTC-USDT"}', timestamp="2026-10-21T00:00:00.000Z"
    )
    prehash = '2026-10-21T00:00:00.000ZPOST/api/v5/trade/order{"instId":"BTC-USDT"}'
    expected_sign = base64.b64encode(
        hmac.new(b"okx-test-secret", prehash.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")
    assert headers["OK-ACCESS-SIGN"] == expected_sign
    assert headers["x-simulated-trading"] == "1"

    # Must refuse OKX_SIMULATED_TRADING != "1"
    with pytest.raises(ValueError, match="OKX_SIMULATED_TRADING=1"):
        make_settings(Venue.OKX_DEMO, OKX_SIMULATED_TRADING="0")

    # Live OKX WS blocked
    with pytest.raises(PaperGateViolationError):
        validate_ws_url("okx_demo", "paper", "wss://ws.okx.com:8443/ws/v5/private", "1")
    with pytest.raises(PaperGateViolationError):
        validate_ws_url("okx_demo", "paper", "wss://wspap.okx.com:8443/ws/v5/private", "0")


async def test_okx_every_http_request_injects_simulated_header_and_maps_duplicates() -> None:
    settings = make_settings(Venue.OKX_DEMO)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USDT", "OKX", Decimal(60000))
    order_store = InMemoryOrderStore(Venue.OKX_DEMO)
    adapter = OkxDemoAdapter(settings, price_repo, order_store)

    seen_headers: list[str | None] = []

    with respx.mock(assert_all_called=False) as router:
        def _inst_handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("x-simulated-trading"))
            return httpx.Response(
                200,
                json={
                    "code": "0",
                    "data": [
                        {"state": "live", "minSz": "0.0001", "lotSz": "0.00001", "tickSz": "0.1"}
                    ],
                },
            )

        def _order_handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("x-simulated-trading"))
            return httpx.Response(
                200, json={"code": "0", "data": [{"ordId": "okx-1", "sCode": "0", "sMsg": ""}]}
            )

        router.get("https://openapi.okx.com/api/v5/public/instruments").mock(
            side_effect=_inst_handler
        )
        post_route = router.post("https://openapi.okx.com/api/v5/trade/order").mock(
            side_effect=_order_handler
        )

        req = make_order_request(
            venue=Venue.OKX_DEMO,
            symbol="BTC/USDT",
            side=Side.BUY,
            order_type=OrderType.MARKET,
            quantity=None,
            notional=Decimal("120.00"),
            limit_price=None,
            client_order_id="3d2c9f10-6a11-5c22-9e44-aaaaaaaaaaaa",
        )
        resp = await adapter.submit_order(req)
        assert resp.broker_order_id == "okx-1"
        assert resp.venue_client_id == "3d2c9f106a115c229e44aaaaaaaaaaaa"
        assert all(h == "1" for h in seen_headers)
        assert len(seen_headers) == 2

        sent = json.loads(post_route.calls[0].request.content)
        assert sent["tdMode"] == "cash"
        assert sent["tgtCcy"] == "quote_ccy"
        assert sent["clOrdId"] == "3d2c9f106a115c229e44aaaaaaaaaaaa"

        # Duplicate clOrdId error 51016
        router.post("https://openapi.okx.com/api/v5/trade/order").mock(
            return_value=httpx.Response(
                200,
                json={
                    "code": "1",
                    "data": [{"sCode": "51016", "sMsg": "Order ID already exists"}],
                },
            )
        )
        with pytest.raises(DuplicateClientOrderError):
            await adapter.submit_order(req)

    await adapter.close()


def test_okx_ws_orders_frame_decimal_parsing() -> None:
    settings = make_settings(Venue.OKX_DEMO)
    adapter = OkxDemoAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.OKX_DEMO)
    )
    frame = json.dumps(
        {
            "arg": {"channel": "orders", "instType": "SPOT"},
            "data": [
                {
                    "instType": "SPOT",
                    "instId": "BTC-USDT",
                    "ordId": "okx-ord-55",
                    "clOrdId": "killbtcusdt8f3c1a2eokx",
                    "side": "sell",
                    "state": "filled",
                    "sz": "0.5",
                    "fillSz": "0.5",
                    "fillPx": "61500.25",
                    "accFillSz": "0.5",
                    "avgPx": "61500.25",
                    "fillFee": "-0.3075",
                    "tradeId": "okx-trade-88",
                    "uTime": "1700000001000",
                }
            ],
        }
    )
    reports = adapter.parse_ws_frame(frame)
    assert len(reports) == 1
    assert reports[0].client_order_id == "kill_btcusdt_8f3c1a2e_okx"
    assert reports[0].status == OrderStatus.FILLED
    assert reports[0].last_qty == Decimal("0.5")
    assert reports[0].last_price == Decimal("61500.25")
    assert reports[0].fee == Decimal("0.3075")
