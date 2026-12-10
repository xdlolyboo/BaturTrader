"""Offline tests for FastAPI routes, dark standby, paper gate, bearer auth, and RSS ETag."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from common.paper_gate import PaperGateViolationError
from sentiment.adapters.rss import RssAdapter, RssFeedConfig
from sentiment.main import create_app


def test_dark_mode_healthz_readyz_and_admin_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTIMENT_ENABLED", "false")
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "test-ops-secret-token")

    app = create_app()
    with TestClient(app) as client:
        h = client.get("/healthz")
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        r = client.get("/readyz")
        assert r.status_code == 200
        assert r.json() == {
            "ready": True,
            "sentiment_enabled": False,
            "leader": False,
        }

        unauth = client.get("/admin/recent")
        assert unauth.status_code == 401

        wrong = client.get("/admin/recent", headers={"Authorization": "Bearer wrong-token"})
        assert wrong.status_code == 401

        ok = client.get(
            "/admin/recent?limit=10",
            headers={"Authorization": "Bearer test-ops-secret-token"},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["sentiment_enabled"] is False
        assert body["leader"] is False
        assert body["bert_backend"] == "onnx_int8"
        assert body["expand_quote_family"] is True
        assert body["recent_events"] == []


def test_active_mode_refuses_non_paper_trading_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTIMENT_ENABLED", "true")
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "test-ops-secret-token")

    app = create_app()
    with pytest.raises(PaperGateViolationError), TestClient(app):
        pass


@pytest.mark.asyncio
async def test_rss_adapter_etag_304_short_circuit() -> None:
    calls = 0
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>CoinDesk</title>
      <item>
        <guid>item-1</guid>
        <title>Bitcoin surges past milestone</title>
        <link>https://www.coindesk.com/item-1</link>
        <description>Short body</description>
      </item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if request.headers.get("if-none-match") == '"etag-1"':
            return httpx.Response(304)
        return httpx.Response(200, text=rss_xml, headers={"ETag": '"etag-1"'})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    adapter = RssAdapter(
        feeds=[RssFeedConfig(name="coindesk", url="https://www.coindesk.com/rss", credibility="HIGH")],
        client=client,
    )
    first = await adapter.fetch_once()
    assert len(first) == 1
    assert first[0].headline == "Bitcoin surges past milestone"

    second = await adapter.fetch_once()
    assert second == []
    assert calls == 2
    await client.aclose()
