"""Smoke tests for unified FastAPI Cloud application."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cloud_api.main import create_app


def test_cloud_app_healthz_and_standby_without_cloud_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """App boots cleanly in standby if cloud DATABASE_URL/REDIS_URL are absent."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("OPS_CONTROL_TOKEN", raising=False)
    monkeypatch.setenv("TRADING_MODE", "paper")

    app = create_app()
    with TestClient(app) as client:
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json() == {"status": "ok"}

        root = client.get("/")
        assert root.status_code == 200
        assert root.json()["mode"] == "paper"

        rz = client.get("/readyz")
        assert rz.status_code == 503
        assert rz.json()["status"] == "standby"

        # Mounted sub-service liveness probes also respond cleanly
        assert client.get("/ingest/healthz").status_code == 200
        assert client.get("/engine/healthz").status_code == 200
        for venue in ("alpaca_paper", "binance_testnet", "bybit_testnet", "okx_demo"):
            resp = client.get(f"/executors/{venue}/healthz")
            assert resp.status_code == 200

        # Telegram webhook returns 503 (not 500 AttributeError) while in standby
        wh = client.post("/telegram/webhook", json={})
        assert wh.status_code == 503

        # /ops/wake requires Bearer OPS_CONTROL_TOKEN
        assert client.post("/ops/wake").status_code == 401


def test_cloud_ops_wake_auth_and_standby_response(monkeypatch: pytest.MonkeyPatch) -> None:
    """/ops/wake validates Bearer token and reports 503 standby when DATABASE_URL is missing."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "test-wake-token-secret-32bytes-minimum")
    monkeypatch.setenv("TRADING_MODE", "paper")

    app = create_app()
    with TestClient(app) as client:
        assert client.post("/ops/wake", headers={"Authorization": "Bearer wrong"}).status_code == 401
        ok_auth = client.post(
            "/ops/wake",
            headers={"Authorization": "Bearer test-wake-token-secret-32bytes-minimum"},
        )
        assert ok_auth.status_code == 503
        body = ok_auth.json()
        assert body["status"] == "standby"
        assert body["ready"] is False
