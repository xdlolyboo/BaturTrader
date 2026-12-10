"""Offline unit tests for common.conncheck."""

from __future__ import annotations

import json
import ssl

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common.admin import verify_ops_token
from common.conncheck import (
    ErrorCategory,
    ProbeResult,
    classify_exception,
    classify_http_failure,
    cli_main,
    create_conncheck_router,
    run_conncheck_suite,
    run_signed_probes,
)


def test_error_classification_and_probe_result() -> None:
    res = ProbeResult(venue="okx_demo", probe="rest_public", ok=True, ms=12)
    assert res.to_dict() == {
        "venue": "okx_demo",
        "probe": "rest_public",
        "ok": True,
        "ms": 12,
        "error": "",
        "skipped": False,
    }

    assert classify_http_failure(451, "") == ErrorCategory.HTTP_451_OR_GEO
    assert (
        classify_http_failure(400, '{"code":0,"msg":"Service unavailable from a restricted location"}')
        == ErrorCategory.HTTP_451_OR_GEO
    )
    assert classify_http_failure(403, "Forbidden") == ErrorCategory.HTTP_403
    assert classify_http_failure(401, "invalid api-key") == ErrorCategory.AUTH
    assert classify_http_failure(200, "50101 invalid") == ErrorCategory.AUTH

    assert classify_exception(httpx.ReadTimeout("timed out")) == ErrorCategory.TIMEOUT
    assert classify_exception(TimeoutError(), stage="ws_recv") == ErrorCategory.NO_FRAME
    assert classify_exception(ssl.SSLError("bad cert")) == ErrorCategory.TLS


async def test_signed_probes_skip_or_fail_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    for k in (
        "ALPACA_API_KEY",
        "ALPACA_API_SECRET",
        "BINANCE_API_KEY",
        "BINANCE_API_SECRET",
        "BYBIT_API_KEY",
        "BYBIT_API_SECRET",
        "OKX_API_KEY",
        "OKX_API_SECRET",
        "OKX_API_PASSPHRASE",
    ):
        monkeypatch.delenv(k, raising=False)

    skipped = await run_signed_probes("okx_demo", require_keys=False)
    assert len(skipped) == 2
    assert all(r.skipped is True and r.error == "skipped" for r in skipped)

    failed = await run_signed_probes("okx_demo", require_keys=True)
    assert len(failed) == 2
    assert all(r.skipped is False and r.ok is False and r.error == "auth" for r in failed)


async def test_conncheck_suite_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")

    async def fake_rest(venue: str, *, timeout: float = 8.0) -> ProbeResult:
        return ProbeResult(venue=venue, probe="rest_public", ok=True, ms=5)

    async def fake_ws(venue: str, *, timeout: float = 8.0) -> ProbeResult | None:
        if venue == "coingecko":
            return None
        return ProbeResult(venue=venue, probe="ws_public", ok=True, ms=8)

    monkeypatch.setattr("common.conncheck.probe_public_rest", fake_rest)
    monkeypatch.setattr("common.conncheck.probe_public_ws", fake_ws)

    results = await run_conncheck_suite("okx_demo", signed=True, require_keys=False)
    assert len(results) == 4  # rest_public, ws_public, rest_signed(skipped), ws_private(skipped)


def test_cli_main_exit_codes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TRADING_MODE", "live")
    assert cli_main(["--venue", "coingecko"]) == 2

    monkeypatch.setenv("TRADING_MODE", "paper")

    async def fake_rest(venue: str, *, timeout: float = 8.0) -> ProbeResult:
        return ProbeResult(venue=venue, probe="rest_public", ok=True, ms=5)

    async def fake_ws(venue: str, *, timeout: float = 8.0) -> ProbeResult | None:
        return None

    monkeypatch.setattr("common.conncheck.probe_public_rest", fake_rest)
    monkeypatch.setattr("common.conncheck.probe_public_ws", fake_ws)

    rc = cli_main(["--venue", "coingecko", "--json"])
    assert rc == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload[0]["venue"] == "coingecko"
    assert payload[0]["ok"] is True


def test_conncheck_router_auth_and_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "ops-token-test-123")

    async def fake_suite(
        venue: str = "all",
        *,
        signed: bool = False,
        require_keys: bool = False,
        timeout: float = 8.0,
    ) -> list[ProbeResult]:
        return [ProbeResult(venue=venue, probe="rest_public", ok=True, ms=3)]

    monkeypatch.setattr("common.conncheck.run_conncheck_suite", fake_suite)

    app = FastAPI()
    app.include_router(create_conncheck_router(verify_ops_token, allowed_venue="okx_demo"))
    client = TestClient(app)

    assert client.get("/admin/conncheck").status_code == 401

    resp = client.get(
        "/admin/conncheck?venue=binance_testnet&signed=1",
        headers={"Authorization": "Bearer ops-token-test-123"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["venue_scope"] == "okx_demo"
    assert body["signed"] is True
    assert body["results"][0]["venue"] == "okx_demo"
