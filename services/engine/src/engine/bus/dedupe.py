"""Dual bar deduplicator: 10k OrderedDict LRU + Redis SET NX EX 86400."""

from __future__ import annotations

from collections import OrderedDict

import redis.asyncio as redis


class BarDeduplicator:
    """Prevents duplicate MarketDataEvent.event_id from stepping O(1) indicators twice
    across in-process retries and rolling-deploy leader handovers.
    """

    def __init__(
        self,
        redis_client: redis.Redis,
        max_local_entries: int = 10_000,
        ttl_sec: int = 86_400,
    ) -> None:
        self._redis = redis_client
        self._max_local = max_local_entries
        self._ttl_sec = ttl_sec
        self._local_lru: OrderedDict[str, None] = OrderedDict()

    def _remember_local(self, event_id: str) -> None:
        self._local_lru[event_id] = None
        self._local_lru.move_to_end(event_id)
        if len(self._local_lru) > self._max_local:
            self._local_lru.popitem(last=False)

    async def is_duplicate_or_mark(self, event_id: str) -> bool:
        """Return True if `event_id` was already processed; otherwise mark it in Redis + LRU."""
        if event_id in self._local_lru:
            self._local_lru.move_to_end(event_id)
            return True

        redis_key = f"engine:dedupe:bar:{event_id}"
        was_set = await self._redis.set(redis_key, "1", nx=True, ex=self._ttl_sec)
        self._remember_local(event_id)
        return not bool(was_set)
