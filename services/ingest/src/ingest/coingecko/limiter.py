"""Async token-bucket rate limiter for CoinGecko free/demo API budgets."""

from __future__ import annotations

import asyncio
import time


class TokenBucket:
    """Token-bucket rate limiter (`rate_per_min=8.0, burst=2`)."""

    def __init__(self, rate_per_min: float = 8.0, burst: int = 2) -> None:
        if rate_per_min <= 0 or burst <= 0:
            raise ValueError("rate_per_min and burst must be > 0")
        self._rate_per_sec = rate_per_min / 60.0
        self._capacity = float(burst)
        self._tokens = float(burst)
        self._last_ts = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until at least 1 token is available and consume it."""
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = max(0.0, now - self._last_ts)
                self._tokens = min(self._capacity, self._tokens + elapsed * self._rate_per_sec)
                self._last_ts = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                wait_s = (1.0 - self._tokens) / self._rate_per_sec
            await asyncio.sleep(wait_s)
