"""Ingest worker: poll enabled adapters, deduplicate by content hash, shed low priority."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque

import httpx
import structlog
from common.leader import LeaderLease
from redis.asyncio import Redis
from redis.exceptions import RedisError

from sentiment.adapters.base import NewsAdapter
from sentiment.models import CanonicalDocument
from sentiment.nlp.normalize import compute_content_hash

logger = structlog.get_logger(__name__)


class DedupStore:
    """24h content-hash deduplication backed by bounded LRU + optional Redis SET NX EX."""

    def __init__(
        self,
        *,
        max_local: int = 10_000,
        ttl_sec: int = 86400,
        redis: Redis | None = None,
    ) -> None:
        self.max_local = max_local
        self.ttl_sec = ttl_sec
        self.redis = redis
        self._seen: OrderedDict[str, None] = OrderedDict()

    async def is_duplicate(self, content_hash: str) -> bool:
        """Return True if `content_hash` was already seen; otherwise record it."""
        if content_hash in self._seen:
            self._seen.move_to_end(content_hash)
            return True

        if len(self._seen) >= self.max_local:
            self._seen.popitem(last=False)
        self._seen[content_hash] = None

        if self.redis is not None:
            key = f"sentiment:dedup:{content_hash}"
            try:
                created = await self.redis.set(key, "1", ex=self.ttl_sec, nx=True)
                if not created:
                    return True
            except RedisError:
                pass
        return False


class PriorityDocQueue:
    """Bounded async queue that sheds lowest-priority documents first when full."""

    def __init__(self, maxsize: int = 256) -> None:
        self.maxsize = max(1, maxsize)
        self._items: deque[tuple[CanonicalDocument, str]] = deque()
        self._not_empty = asyncio.Condition()
        self.drops_total: int = 0

    def qsize(self) -> int:
        return len(self._items)

    async def put_shed(self, doc: CanonicalDocument, content_hash: str) -> bool:
        """Enqueue item, dropping lowest-priority (highest priority int) if full."""
        async with self._not_empty:
            if len(self._items) >= self.maxsize:
                # Find lowest-priority item (highest priority number)
                worst_idx = max(
                    range(len(self._items)),
                    key=lambda idx: self._items[idx][0].priority,
                )
                worst_prio = self._items[worst_idx][0].priority
                if doc.priority > worst_prio:
                    self.drops_total += 1
                    return False
                del self._items[worst_idx]
                self.drops_total += 1
            self._items.append((doc, content_hash))
            self._not_empty.notify(1)
            return True

    async def get_batch(
        self,
        *,
        max_items: int = 8,
        gather_window_sec: float = 0.05,
    ) -> list[tuple[CanonicalDocument, str]]:
        """Wait for at least one document, then micro-batch up to `max_items`."""
        async with self._not_empty:
            while not self._items:
                await self._not_empty.wait()
            batch: list[tuple[CanonicalDocument, str]] = [self._items.popleft()]

        if len(batch) < max_items and gather_window_sec > 0:
            await asyncio.sleep(gather_window_sec)
            async with self._not_empty:
                while self._items and len(batch) < max_items:
                    batch.append(self._items.popleft())
        return batch


async def run_ingest_cycle(
    adapters: list[NewsAdapter],
    dedup: DedupStore,
    queue: PriorityDocQueue,
) -> int:
    """Run one poll cycle across all enabled adapters."""
    enqueued = 0
    for adapter in adapters:
        try:
            docs = await adapter.fetch_once()
        except PermissionError:
            raise
        except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
            logger.warning(
                "adapter_poll_error",
                adapter=getattr(adapter, "source_key", "unknown"),
                error=str(exc),
            )
            continue

        for doc in docs:
            c_hash = compute_content_hash(doc.headline, doc.body)
            if await dedup.is_duplicate(c_hash):
                continue
            if await queue.put_shed(doc, c_hash):
                enqueued += 1
    return enqueued


async def run_ingest_worker(
    *,
    adapters: list[NewsAdapter],
    dedup: DedupStore,
    queue: PriorityDocQueue,
    lease: LeaderLease,
    stop_event: asyncio.Event,
    poll_interval_sec: int = 60,
) -> None:
    """Periodically poll adapters while `lease.is_leader` is held."""
    while not stop_event.is_set():
        if lease.is_leader:
            await run_ingest_cycle(adapters, dedup, queue)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=float(poll_interval_sec))
        except TimeoutError:
            pass
