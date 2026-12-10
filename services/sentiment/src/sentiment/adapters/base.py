"""Base adapter protocol, token-bucket rate limiter, and forbidden venue-host guard."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
from common.paper_gate import ALLOWED_PAPER_HOSTS, FORBIDDEN_PRODUCTION_HOSTS

from sentiment.models import CanonicalDocument

# Appendix A + common.paper_gate exchange hosts: services/sentiment must NEVER dial any venue.
_APPENDIX_A_VENUE_HOSTS: frozenset[str] = frozenset(
    {
        # Alpaca
        "paper-api.alpaca.markets",
        "api.alpaca.markets",
        "stream.data.alpaca.markets",
        "data.alpaca.markets",
        # Binance
        "testnet.binance.vision",
        "stream.testnet.binance.vision",
        "ws-api.testnet.binance.vision",
        "api.binance.com",
        "api1.binance.com",
        "api2.binance.com",
        "api3.binance.com",
        "stream.binance.com",
        "ws-api.binance.com",
        "fapi.binance.com",
        "dapi.binance.com",
        "testnet.binancefuture.com",
        # Bybit
        "api-testnet.bybit.com",
        "stream-testnet.bybit.com",
        "api.bybit.com",
        "stream.bybit.com",
        "api-demo.bybit.com",
        # OKX
        "openapi.okx.com",
        "wspap.okx.com",
        "ws.okx.com",
        "wsaws.okx.com",
        "www.okx.com",
    }
)

_PAPER_VENUE_HOSTS: frozenset[str] = frozenset().union(
    *(
        hosts
        for venue, hosts in ALLOWED_PAPER_HOSTS.items()
        if venue in {"alpaca_paper", "binance_testnet", "bybit_testnet", "okx_demo"}
    )
)

FORBIDDEN_VENUE_HOSTS: frozenset[str] = (
    _APPENDIX_A_VENUE_HOSTS | FORBIDDEN_PRODUCTION_HOSTS | _PAPER_VENUE_HOSTS
)

FORBIDDEN_VENUE_DOMAINS: tuple[str, ...] = (
    "alpaca.markets",
    "binance.com",
    "binance.vision",
    "binancefuture.com",
    "bybit.com",
    "okx.com",
)


def assert_no_venue_host(url: str) -> str:
    """Raise PermissionError if `url` targets any Alpaca, Binance, Bybit, or OKX host."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise PermissionError(f"Outbound sentiment URL missing hostname: {url!r}")
    if host in FORBIDDEN_VENUE_HOSTS or any(
        host == domain or host.endswith(f".{domain}") for domain in FORBIDDEN_VENUE_DOMAINS
    ):
        raise PermissionError(
            f"Forbidden exchange/venue host {host!r} blocked in services/sentiment"
        )
    return url


async def forbidden_venue_host_hook(request: httpx.Request) -> None:
    """httpx request event hook blocking any outbound call to an exchange host."""
    assert_no_venue_host(str(request.url))


def create_sentiment_http_client(
    *,
    timeout: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
    **client_kwargs: Any,
) -> httpx.AsyncClient:
    """Build an httpx.AsyncClient with the forbidden venue-host guard attached."""
    raw_hooks = dict(client_kwargs.pop("event_hooks", {}) or {})
    request_hooks = list(raw_hooks.get("request", []))
    request_hooks.insert(0, forbidden_venue_host_hook)
    raw_hooks["request"] = request_hooks
    client_kwargs.pop("follow_redirects", None)
    return httpx.AsyncClient(
        timeout=timeout,
        transport=transport,
        event_hooks=raw_hooks,
        follow_redirects=False,
        **client_kwargs,
    )


class AsyncTokenBucket:
    """Simple async token-bucket rate limiter for adapter requests."""

    def __init__(self, rate_per_minute: float, *, min_interval_sec: float = 0.0) -> None:
        if rate_per_minute <= 0:
            raise ValueError("rate_per_minute must be > 0")
        self.capacity = max(1.0, rate_per_minute)
        self.refill_per_sec = rate_per_minute / 60.0
        self.min_interval_sec = min_interval_sec
        self._tokens = self.capacity
        self._last_refill = time.monotonic()
        self._last_acquire = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = max(0.0, now - self._last_refill)
                self._tokens = min(self.capacity, self._tokens + elapsed * self.refill_per_sec)
                self._last_refill = now

                since_last = now - self._last_acquire
                interval_wait = max(0.0, self.min_interval_sec - since_last)
                token_wait = 0.0 if self._tokens >= 1.0 else (1.0 - self._tokens) / self.refill_per_sec
                wait_for = max(interval_wait, token_wait)
                if wait_for <= 0.0:
                    self._tokens -= 1.0
                    self._last_acquire = now
                    return
                await asyncio.sleep(wait_for)


class NewsAdapter(Protocol):
    """Protocol implemented by all sentiment ingest adapters."""

    source_key: str

    async def fetch_once(self) -> list[CanonicalDocument]: ...
