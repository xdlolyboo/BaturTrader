"""Redis ops heartbeat, pause state, and per-venue bar freshness writers."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import redis.asyncio as redis
import structlog
from redis.exceptions import RedisError

from engine.domain.enums import VenueId

log = structlog.get_logger(__name__)

HEARTBEAT_KEY = "ops:engine:heartbeat"
PAUSED_KEY = "ops:engine:paused"
LAST_BAR_KEY_PREFIX = "ops:engine:last_bar_ms:"


class OpsHeartbeat:
    """Publishes engine liveness and pause telemetry to Redis ops keys."""

    def __init__(
        self,
        redis_client: redis.Redis,
        *,
        leader: Any | None = None,
        interval_sec: float = 5.0,
        ttl_ms: int = 30_000,
        last_bar_ttl_ms: int = 180_000,
    ) -> None:
        self._redis = redis_client
        self._leader = leader
        self.interval_sec = interval_sec
        self.ttl_ms = ttl_ms
        self.last_bar_ttl_ms = last_bar_ttl_ms

    async def beat(self) -> None:
        """Write epoch-ms heartbeat when this instance holds `lease:engine`."""
        if self._leader is not None and not bool(getattr(self._leader, "is_leader", False)):
            return
        now_ms = str(int(time.time() * 1000))
        await self._redis.set(HEARTBEAT_KEY, now_ms, px=self.ttl_ms)

    async def set_paused(self, paused: bool) -> None:
        """Persist `ops:engine:paused` confirmation flag ('1' or '0')."""
        await self._redis.set(PAUSED_KEY, "1" if paused else "0")

    async def record_last_bar(self, venue: VenueId, ts_ms: int) -> None:
        """Update `ops:engine:last_bar_ms:{venue}` freshness timestamp."""
        await self._redis.set(
            f"{LAST_BAR_KEY_PREFIX}{venue.value}",
            str(ts_ms),
            px=self.last_bar_ttl_ms,
        )

    async def run(self, stop_event: asyncio.Event) -> None:
        """Periodically emit `ops:engine:heartbeat` every `interval_sec`."""
        while not stop_event.is_set():
            try:
                await self.beat()
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError, TimeoutError) as exc:
                log.warning("ops_heartbeat_failed", error=str(exc))

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.interval_sec)
            except TimeoutError:
                pass
