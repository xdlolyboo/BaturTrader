"""Offline tests for AlpacaPaperAdapter, BinanceTestnetAdapter, and PaperGate safety."""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal

import httpx
import pytest
import respx
from conftest import InMemoryOrderStore, InMemoryPriceRepository, make_order_request, make_settings

from common.paper_gate import PaperGateViolationError
from executor.adapters import build_adapter, build_adapter_by_name
from executor.adapters.alpaca import AlpacaPaperAdapter
from executor.adapters.binance import BinanceTestnetAdapter
from executor.domain import (
    DuplicateClientOrderError,
    OrderStatus,
    OrderType,
    RiskRejectedError,
    Side,
    SubmitInDoubtError,
    TimeInForce,
    Venue,
)


def test_build_adapter_refuses_live_brokers() -> None:
    settings = make_settings(Venue.ALPACA_PAPER)
    price_repo = InMemoryPriceRepository()
    order_store = InMemoryOrderStore(Venue.ALPACA_PAPER)

    for live_name in ("alpaca_live", "binance_live", "bybit_live", "okx_live", "kraken_live"):
        with pytest.raises(PaperGateViolationError):
            build_adapter_by_name(
                live_name, settings, price_repo=price_repo, order_store=order_store
            )

    adapter = build_adapter(settings, price_repo=price_repo, order_store=order_store)
    assert isinstance(adapter, AlpacaPaperAdapter)


async def test_alpaca_submit_day_coercion_duplicate_and_paper_gate() -> None:
    settings = make_settings(Venue.ALPACA_PAPER)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USD", "ALPACA", Decimal(60000))
    order_store = InMemoryOrderStore(Venue.ALPACA_PAPER)
    adapter = AlpacaPaperAdapter(settings, price_repo, order_store)

    with respx.mock(assert_all_called=False) as router:
        router.get("https://paper-api.alpaca.markets/v2/assets/BTCUSD").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tradable": True,
                    "fractionable": True,
                    "min_order_size": "0.0001",
                    "min_trade_increment": "0.0001",
                    "price_increment": "0.01",
                },
            )
        )
        post_route = router.post("https://paper-api.alpaca.markets/v2/orders").mock(
            return_value=httpx.Response(200, json={"id": "alp-ord-1", "status": "new"})
        )

        req = make_order_request(
            venue=Venue.ALPACA_PAPER,
            symbol="BTC/USD",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            quantity=Decimal("0.05"),
            limit_price=Decimal("59950.1234"),
            time_in_force=TimeInForce.DAY,
        )
        resp = await adapter.submit_order(req)
        assert resp.broker_order_id == "alp-ord-1"
        assert resp.effective_tif == TimeInForce.GTC
        assert resp.quantized_price == Decimal("59950.12")
        sent_body = json.loads(post_route.calls[0].request.content)
        assert sent_body["time_in_force"] == "gtc"
        assert sent_body["client_order_id"] == req.client_order_id

        # Duplicate client_order_id -> DuplicateClientOrderError
        router.post("https://paper-api.alpaca.markets/v2/orders").mock(
            return_value=httpx.Response(
                422, json={"message": "client_order_id must be unique"}
            )
        )
        with pytest.raises(DuplicateClientOrderError):
            await adapter.submit_order(req)

        # FOK rejected
        fok_req = make_order_request(
            venue=Venue.ALPACA_PAPER,
            symbol="BTC/USD",
            time_in_force=TimeInForce.FOK,
        )
        with pytest.raises(RiskRejectedError) as exc_info:
            await adapter.submit_order(fok_req)
        assert exc_info.value.code == "RISK_UNSUPPORTED"

        # Live host blocked by PaperGateTransport
        with pytest.raises(PaperGateViolationError):
            await adapter._client.get("https://api.alpaca.markets/v2/account")

    await adapter.close()


def test_alpaca_ws_trade_updates_decimal_parsing() -> None:
    settings = make_settings(Venue.ALPACA_PAPER)
    adapter = AlpacaPaperAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.ALPACA_PAPER)
    )
    frame = json.dumps(
        {
            "stream": "trade_updates",
            "data": {
                "event": "fill",
                "execution_id": "exec-alp-99",
                "qty": "0.125",
                "price": "61234.56",
                "order": {
                    "id": "alp-ord-99",
                    "client_order_id": "3d2c9f10-6a11-5c22-9e44-aaaaaaaaaaaa",
                    "symbol": "BTC/USD",
                    "side": "buy",
                    "qty": "0.125",
                    "filled_qty": "0.125",
                    "filled_avg_price": "61234.56",
                },
            },
        }
    )
    report = adapter.parse_ws_frame(frame)
    assert report is not None
    assert report.status == OrderStatus.FILLED
    assert report.last_qty == Decimal("0.125")
    assert report.last_price == Decimal("61234.56")
    assert report.avg_fill_price == Decimal("61234.56")
    assert isinstance(report.last_price, Decimal)


def test_binance_hmac_sha256_vector() -> None:
    """Official Binance Spot HMAC-SHA256 signing vector verification."""
    settings = make_settings(
        Venue.BINANCE_TESTNET,
        BINANCE_API_KEY="vmPUZE6mv9SD5VNHk4HlWFsOr6aKE2zvsw0MuIgwCIPy6utIco14y7Ju91duEh8A",
        BINANCE_API_SECRET="NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j",
    )
    adapter = BinanceTestnetAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.BINANCE_TESTNET)
    )
    params: dict[str, str | int] = {
        "symbol": "LTCBTC",
        "side": "BUY",
        "type": "LIMIT",
        "timeInForce": "GTC",
        "quantity": 1,
        "price": "0.1",
        "recvWindow": 5000,
        "timestamp": 1499827319559,
    }
    signed = adapter._sign_params(params)
    expected_qs = (
        "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC"
        "&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559"
    )
    expected_sig = hmac.new(
        b"NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j",
        expected_qs.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert signed == f"{expected_qs}&signature={expected_sig}"
    assert (
        expected_sig
        == "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"
    )


async def test_binance_notional_market_buy_5xx_in_doubt_and_geo_probe() -> None:
    settings = make_settings(Venue.BINANCE_TESTNET)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price("BTC/USDT", "BINANCE", Decimal(60000))
    order_store = InMemoryOrderStore(Venue.BINANCE_TESTNET)
    adapter = BinanceTestnetAdapter(settings, price_repo, order_store)

    with respx.mock(assert_all_called=False) as router:
        router.get("https://testnet.binance.vision/api/v3/exchangeInfo").mock(
            return_value=httpx.Response(
                200,
                json={
                    "symbols": [
                        {
                            "status": "TRADING",
                            "isSpotTradingAllowed": True,
                            "filters": [
                                {"filterType": "LOT_SIZE", "minQty": "0.00001", "stepSize": "0.00001"},
                                {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                                {"filterType": "NOTIONAL", "minNotional": "5.0"},
                            ],
                        }
                    ]
                },
            )
        )
        post_route = router.post("https://testnet.binance.vision/api/v3/order").mock(
            return_value=httpx.Response(200, json={"orderId": 123456, "status": "NEW"})
        )

        req = make_order_request(
            venue=Venue.BINANCE_TESTNET,
            symbol="BTC/USDT",
            side=Side.BUY,
            order_type=OrderType.MARKET,
            quantity=None,
            notional=Decimal("100.509"),
            limit_price=None,
        )
        resp = await adapter.submit_order(req)
        assert resp.broker_order_id == "123456"
        query = post_route.calls[0].request.url.query.decode()
        assert "quoteOrderQty=100.50" in query
        assert f"newClientOrderId={req.client_order_id}" in query

        # 5xx -> SubmitInDoubtError (never blind retry)
        router.post("https://testnet.binance.vision/api/v3/order").mock(
            return_value=httpx.Response(503, text="upstream busy")
        )
        with pytest.raises(SubmitInDoubtError):
            await adapter.submit_order(req)

        # HTTP 451 geo-block on probe_signed_rest
        router.get("https://testnet.binance.vision/api/v3/account").mock(
            return_value=httpx.Response(451, text="Service unavailable from a restricted location")
        )
        probe = await adapter.probe_signed_rest()
        assert probe.ok is False
        assert probe.error == "http_451_or_geo"

        # Production host blocked by PaperGateTransport
        with pytest.raises(PaperGateViolationError):
            await adapter._client.get("https://api.binance.com/api/v3/time")

    await adapter.close()


def test_binance_ws_execution_report_decimal_parsing() -> None:
    settings = make_settings(Venue.BINANCE_TESTNET)
    adapter = BinanceTestnetAdapter(
        settings, InMemoryPriceRepository(), InMemoryOrderStore(Venue.BINANCE_TESTNET)
    )
    frame = json.dumps(
        {
            "e": "executionReport",
            "E": 1700000000123,
            "s": "ETHUSDT",
            "c": "3d2c9f10-6a11-5c22-9e44-bbbbbbbbbbbb",
            "S": "BUY",
            "x": "TRADE",
            "X": "PARTIALLY_FILLED",
            "q": "2.000",
            "l": "0.500",
            "L": "3100.25",
            "z": "0.500",
            "Z": "1550.125",
            "n": "0.0005",
            "i": 998877,
            "t": 445566,
        }
    )
    report = adapter.parse_ws_frame(frame)
    assert report is not None
    assert report.symbol == "ETH/USDT"
    assert report.status == OrderStatus.PARTIALLY_FILLED
    assert report.exec_id == "445566"
    assert report.last_qty == Decimal("0.500")
    assert report.last_price == Decimal("3100.25")
    assert report.avg_fill_price == Decimal("3100.25")
    assert report.remaining_qty == Decimal("1.500")
