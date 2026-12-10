"""Offline unit tests for common.paper_gate."""

from __future__ import annotations

import httpx
import pytest

from common.paper_gate import (
    ALLOWED_HOSTS_BY_VENUE,
    ALLOWED_PAPER_HOSTS,
    FORBIDDEN_HOSTS,
    FORBIDDEN_PRODUCTION_HOSTS,
    PaperGateError,
    PaperGateTransport,
    PaperGateViolationError,
    assert_paper_trading_mode,
    assert_url_allowed,
    create_guarded_http_client,
    guarded_async_client,
    validate_ws_url,
)


def test_compatibility_exports() -> None:
    assert PaperGateError is PaperGateViolationError
    assert ALLOWED_HOSTS_BY_VENUE is ALLOWED_PAPER_HOSTS
    assert FORBIDDEN_HOSTS is FORBIDDEN_PRODUCTION_HOSTS
    assert guarded_async_client is create_guarded_http_client


def test_trading_mode_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    assert_paper_trading_mode()

    monkeypatch.setenv("TRADING_MODE", "live")
    with pytest.raises(PaperGateViolationError):
        assert_paper_trading_mode()

    monkeypatch.delenv("TRADING_MODE", raising=False)
    with pytest.raises(PaperGateViolationError):
        assert_paper_trading_mode()


def test_allowlist_and_short_source_normalization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    assert_url_allowed("https://paper-api.alpaca.markets/v2/account", "ALPACA")
    assert_url_allowed("https://testnet.binance.vision/api/v3/time", "BINANCE")
    assert_url_allowed("https://api-testnet.bybit.com/v5/market/time", "BYBIT")
    assert_url_allowed("wss://wspap.okx.com:8443/ws/v5/business", "OKX")
    assert_url_allowed("https://api.coingecko.com/api/v3/ping", "COINGECKO")

    for forbidden_url, target in [
        ("https://api.alpaca.markets/v2/account", "alpaca_paper"),
        ("https://api.binance.com/api/v3/time", "binance_testnet"),
        ("wss://stream.binance.com:9443/ws", "binance_testnet"),
        ("https://api-demo.bybit.com/v5/market/time", "bybit_testnet"),
        ("wss://ws.okx.com:8443/ws/v5/public", "okx_demo"),
    ]:
        with pytest.raises(PaperGateViolationError):
            assert_url_allowed(forbidden_url, target)


def test_okx_simulated_header_and_ws_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.delenv("OKX_SIMULATED_TRADING", raising=False)

    # Public OKX WS works without OKX_SIMULATED_TRADING
    assert (
        validate_ws_url(
            "okx_demo",
            "paper",
            "wss://wspap.okx.com:8443/ws/v5/business",
        )
        == "wss://wspap.okx.com:8443/ws/v5/business"
    )

    # Private OKX WS requires OKX_SIMULATED_TRADING=1
    with pytest.raises(PaperGateViolationError):
        validate_ws_url("okx_demo", "paper", "wss://wspap.okx.com:8443/ws/v5/private", "")

    assert (
        validate_ws_url("okx_demo", "paper", "wss://wspap.okx.com:8443/ws/v5/private", "1")
        == "wss://wspap.okx.com:8443/ws/v5/private"
    )


async def test_paper_gate_transport_injects_okx_header_and_blocks_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        return httpx.Response(200, json={"code": "0"})

    mock = httpx.MockTransport(handler)

    # Agent 4 positional/keyword args
    transport = PaperGateTransport("okx_demo", "paper", "1", inner=mock)
    async with httpx.AsyncClient(transport=transport) as client:
        resp = await client.get("https://openapi.okx.com/api/v5/account/balance")
        assert resp.status_code == 200
        assert seen_headers.get("x-simulated-trading") == "1"

        with pytest.raises(PaperGateViolationError):
            await client.get("https://api.binance.com/api/v3/time")

    # Agent 4 missing OKX simulated flag fails closed
    with pytest.raises(PaperGateViolationError):
        PaperGateTransport("okx_demo", "paper", "")

    # Agent 1 kwargs style
    monkeypatch.setenv("OKX_SIMULATED_TRADING", "1")
    async with create_guarded_http_client(
        "OKX", require_okx_simulated_env=True, inner=mock
    ) as client:
        resp = await client.get("https://openapi.okx.com/api/v5/public/time")
        assert resp.status_code == 200
