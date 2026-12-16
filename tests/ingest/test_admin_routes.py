"""Offline tests for FastAPI /healthz, /readyz, /admin/lanes, /admin/conncheck, and CoinGecko."""

from __future__ import annotations

import logging
from decimal import Decimal

import httpx
import pytest
import respx
from httpx import ASGITransport

from common.conncheck import ProbeResult
from ingest.coingecko.poller import CoinGeckoPoller
from ingest.config import IngestSettings
from ingest.main import IngestRuntime, app


class _DummyPool:
    async def fetchval(self, _sql: str) -> int:
        return 1


class _DummyRedis:
    async def ping(self) -> bool:
        return True


class _DummyLease:
    is_leader = True
    fencing_token = 4


async def test_healthz_and_admin_routes_bearer_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/postgres")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "ops-secret-token-xyz-123456")

    settings = IngestSettings(_env_file=None)
    rt = IngestRuntime(settings)
    rt.pool_live = _DummyPool()  # type: ignore[assignment]
    rt.redis = _DummyRedis()  # type: ignore[assignment]
    rt.lease = _DummyLease()  # type: ignore[assignment]
    rt.telemetry["ALPACA"].connected = True
    rt.telemetry["ALPACA"].last_bar_ts_ms = 1772668800000
    app.state.rt = rt

    async def fake_suite(
        venue: str = "all",
        *,
        signed: bool = False,
        require_keys: bool = False,
        timeout: float = 8.0,
    ) -> list[ProbeResult]:
        return [
            ProbeResult(venue=venue, probe="rest_public", ok=True, ms=10),
        ]

    monkeypatch.setattr("common.conncheck.run_conncheck_suite", fake_suite)

    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Unauthenticated /healthz -> 200
        health_resp = await client.get("/healthz")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"status": "ok"}

        # /readyz -> 200 leader
        ready_resp = await client.get("/readyz")
        assert ready_resp.status_code == 200
        assert ready_resp.json()["state"] == "leader"
        assert ready_resp.json()["is_leader"] is True

        # Missing or wrong Bearer token -> 401
        assert (await client.get("/admin/lanes")).status_code == 401
        assert (
            await client.get("/admin/lanes", headers={"Authorization": "Bearer wrong-token"})
        ).status_code == 401
        assert (await client.get("/admin/conncheck")).status_code == 401
        assert (
            await client.get("/admin/conncheck", headers={"Authorization": "Bearer wrong-token"})
        ).status_code == 401

        auth_headers = {"Authorization": "Bearer ops-secret-token-xyz-123456"}

        # Valid token -> /admin/lanes
        lanes_resp = await client.get("/admin/lanes", headers=auth_headers)
        assert lanes_resp.status_code == 200
        lanes_body = lanes_resp.json()
        assert lanes_body["service"] == "ingest"
        assert lanes_body["is_leader"] is True
        assert set(lanes_body["lanes"].keys()) == {"ALPACA", "BINANCE", "BYBIT", "OKX"}
        assert lanes_body["lanes"]["ALPACA"]["connected"] is True

        # Valid token -> /admin/conncheck (allowed_venue=None -> honors query param)
        conn_resp = await client.get("/admin/conncheck?venue=okx_demo", headers=auth_headers)
        assert conn_resp.status_code == 200
        conn_body = conn_resp.json()
        assert conn_body["ok"] is True
        assert conn_body["venue_scope"] == "okx_demo"
        assert conn_body["signed"] is False
        assert conn_body["results"][0]["venue"] == "okx_demo"


async def test_coingecko_poller_429_backoff_and_cache(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    poller = CoinGeckoPoller(
        ids=["bitcoin", "ethereum"],
        period_s=900.0,
        api_key="cg-demo-key",
    )

    with respx.mock(assert_all_mocked=True) as router:
        router.get("https://api.coingecko.com/api/v3/coins/markets").mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "0.1"}),
                httpx.Response(
                    200,
                    json=[
                        {
                            "id": "bitcoin",
                            "market_cap_rank": 1,
                            "market_cap": 1270000000000,
                            "total_volume": 42000000000,
                            "circulating_supply": 19800000,
                        }
                    ],
                ),
            ]
        )
        router.get("https://api.coingecko.com/api/v3/global").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"market_cap_percentage": {"btc": 52.1}}},
            )
        )

        with caplog.at_level(logging.WARNING):
            snapshots = await poller.poll_once()

    assert poller.rate_limit_hits == 1
    assert "BTC/USD" in snapshots
    assert "BTC/USDT" in snapshots
    assert snapshots["BTC/USD"].btc_dominance_pct == Decimal("52.1")


@pytest.mark.asyncio
async def test_disabled_coingecko_poller_waits_for_stop_without_spinning() -> None:
    """Disabled CoinGeckoPoller under supervise() must block on stop instead of busy-looping."""
    import asyncio

    from ingest.supervisor import supervise

    calls = 0
    poller = CoinGeckoPoller(ids=["bitcoin"], period_s=60.0, api_key="")
    stop = asyncio.Event()

    async def _run() -> None:
        nonlocal calls
        calls += 1
        await poller.run(stop)

    task = asyncio.create_task(supervise("coingecko.poll", _run, stop, base_delay=0.05))
    await asyncio.sleep(0.05)
    assert calls == 1
    assert not task.done()
    stop.set()
    await asyncio.wait_for(task, timeout=1.0)
    assert calls == 1
