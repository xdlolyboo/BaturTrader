"""Offline tests for common.paper_gate, OKX business WS allowlist, and conncheck."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
import respx

from common.conncheck import probe_public_rest, probe_public_ws, run_public_probes
from common.paper_gate import PaperGateError, assert_url_allowed, guarded_async_client
from ingest.binance.rest import GeoBlockError, iter_klines


def test_paper_gate_blocks_live_hosts_and_allows_okx_business(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")

    with pytest.raises(PaperGateError):
        assert_url_allowed("wss://stream.binance.com/ws", "BINANCE")

    with pytest.raises(PaperGateError):
        assert_url_allowed("https://api.bybit.com/v5/market/time", "BYBIT")

    with pytest.raises(PaperGateError):
        assert_url_allowed("wss://ws.okx.com:8443/ws/v5/public", "OKX")

    assert (
        assert_url_allowed("wss://wspap.okx.com:8443/ws/v5/public", "OKX")
        == "wss://wspap.okx.com:8443/ws/v5/public"
    )
    assert (
        assert_url_allowed("wss://wspap.okx.com:8443/ws/v5/business", "OKX")
        == "wss://wspap.okx.com:8443/ws/v5/business"
    )


async def test_guarded_client_enforces_per_request_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    async with guarded_async_client("BINANCE") as client:
        with pytest.raises(PaperGateError):
            await client.get("https://api.binance.com/api/v3/time")


async def test_conncheck_public_rest_probes_and_geo_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    monkeypatch.setenv("ALPACA_API_SECRET", "test-secret")

    with respx.mock(assert_all_mocked=True) as router:
        router.get("https://data.alpaca.markets/v1beta3/crypto/us/bars").mock(
            return_value=httpx.Response(200, json={"bars": {"BTC/USD": []}})
        )
        router.get("https://testnet.binance.vision/api/v3/time").mock(
            return_value=httpx.Response(
                451,
                json={"code": 0, "msg": "Service unavailable from a restricted location."},
            )
        )
        router.get("https://api-testnet.bybit.com/v5/market/time").mock(
            return_value=httpx.Response(200, json={"retCode": 0, "result": {}})
        )
        router.get("https://openapi.okx.com/api/v5/public/time").mock(
            return_value=httpx.Response(200, json={"code": "0", "data": [{"ts": "1"}]})
        )
        router.get("https://api.coingecko.com/api/v3/ping").mock(
            return_value=httpx.Response(200, json={"gecko_says": "(V3) To the Moon!"})
        )

        async def fake_ws(venue: str, *, timeout: float = 8.0):
            from common.conncheck import ProbeResult

            if venue == "coingecko":
                return None
            return ProbeResult(venue=venue, probe="ws_public", ok=True, ms=5)

        monkeypatch.setattr("common.conncheck.probe_public_ws", fake_ws)
        results = await run_public_probes("all")

    by_key = {(r.venue, r.probe): r for r in results}
    assert by_key[("alpaca_paper", "rest_public")].ok is True
    assert by_key[("binance_testnet", "rest_public")].ok is False
    assert by_key[("binance_testnet", "rest_public")].error == "http_451_or_geo"
    assert by_key[("bybit_testnet", "rest_public")].ok is True
    assert by_key[("okx_demo", "rest_public")].ok is True
    assert by_key[("coingecko", "rest_public")].ok is True


async def test_bybit_ws_probe_no_frame_vs_data_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")

    class _FakeWS:
        def __init__(self, frames: list[str], *, hang: bool = False) -> None:
            self._frames = list(frames)
            self._hang = hang
            self.sent: list[str] = []

        async def send(self, data: str) -> None:
            self.sent.append(data)

        async def recv(self) -> str:
            if self._frames:
                return self._frames.pop(0)
            if self._hang:
                await asyncio.sleep(5.0)
            return ""

    # Empty / timeout waiting for data frame -> no_frame
    @asynccontextmanager
    async def fake_connect_no_frame(url: str, target: str, **kwargs):
        yield _FakeWS([], hang=True)

    monkeypatch.setattr("common.conncheck.guarded_ws_connect", fake_connect_no_frame)
    res_timeout = await probe_public_ws("bybit_testnet", timeout=0.05)
    assert res_timeout is not None
    assert res_timeout.ok is False
    assert res_timeout.error == "no_frame"

    # Ticker data frame received -> ok=True
    @asynccontextmanager
    async def fake_connect_ok(url: str, target: str, **kwargs):
        yield _FakeWS(
            [json.dumps({"topic": "tickers.BTCUSDT", "data": {"lastPrice": "64280.0"}})]
        )

    monkeypatch.setattr("common.conncheck.guarded_ws_connect", fake_connect_ok)
    res_ok = await probe_public_ws("bybit_testnet", timeout=0.5)
    assert res_ok is not None
    assert res_ok.ok is True


async def test_binance_rest_451_classifies_geo_block_without_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    with respx.mock(assert_all_mocked=True) as router:
        router.get("https://testnet.binance.vision/api/v3/klines").mock(
            return_value=httpx.Response(451, json={"msg": "restricted location"})
        )
        with pytest.raises(GeoBlockError, match="http_451_or_geo"):
            async for _ in iter_klines(
                "https://testnet.binance.vision/api",
                "BTCUSDT",
                1772668800000,
                1772668860000,
            ):
                pass

    with respx.mock(assert_all_mocked=True) as router:
        router.get("https://testnet.binance.vision/api/v3/time").mock(
            return_value=httpx.Response(451, json={"msg": "restricted location"})
        )
        res = await probe_public_rest("binance_testnet")
    assert res.ok is False
    assert res.error == "http_451_or_geo"
