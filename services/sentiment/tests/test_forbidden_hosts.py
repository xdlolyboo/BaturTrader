"""Offline tests for outbound forbidden venue-host guard across Alpaca/Binance/Bybit/OKX."""

from __future__ import annotations

import httpx
import pytest

from sentiment.adapters.base import FORBIDDEN_VENUE_HOSTS, create_sentiment_http_client


@pytest.mark.asyncio
@pytest.mark.parametrize("host", sorted(FORBIDDEN_VENUE_HOSTS))
async def test_forbidden_venue_hosts_blocked(host: str) -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text="should never execute"))
    async with create_sentiment_http_client(transport=transport) as client:
        with pytest.raises(PermissionError):
            await client.get(f"https://{host}/api/v1/test")


@pytest.mark.asyncio
async def test_non_venue_rss_host_allowed() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text="<rss/>"))
    async with create_sentiment_http_client(transport=transport) as client:
        resp = await client.get("https://www.coindesk.com/arc/outboundfeeds/rss/")
        assert resp.status_code == 200
