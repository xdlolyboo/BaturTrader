"""Exact headline LLM verification cache (in-memory TTL + optional Redis)."""

from __future__ import annotations

import time
from collections import OrderedDict
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from sentiment.llm.schema import LlmVerificationOutput
from sentiment.nlp.normalize import headline_cache_hash


class HeadlineCache:
    """24h TTL cache keyed by `sentiment:llm_cache:{sha256(normalized_headline)}`."""

    def __init__(
        self,
        *,
        ttl_sec: int = 86400,
        max_entries: int = 2048,
        redis: Redis | None = None,
    ) -> None:
        self.ttl_sec = ttl_sec
        self.max_entries = max_entries
        self.redis = redis
        self._local: OrderedDict[str, tuple[float, str]] = OrderedDict()

    @staticmethod
    def cache_key(headline: str) -> str:
        return f"sentiment:llm_cache:{headline_cache_hash(headline)}"

    async def get(self, headline: str) -> LlmVerificationOutput | None:
        key = self.cache_key(headline)
        now = time.monotonic()

        cached = self._local.get(key)
        if cached is not None:
            expires_at, payload = cached
            if expires_at > now:
                self._local.move_to_end(key)
                try:
                    return LlmVerificationOutput.model_validate_json(payload)
                except ValueError:
                    self._local.pop(key, None)
            else:
                self._local.pop(key, None)

        if self.redis is not None:
            try:
                raw: Any = await self.redis.get(key)
                if raw:
                    text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                    parsed = LlmVerificationOutput.model_validate_json(text)
                    self._put_local(key, parsed.model_dump_json(), now)
                    return parsed
            except (RedisError, ValueError):
                return None
        return None

    def _put_local(self, key: str, payload: str, now: float) -> None:
        if key not in self._local and len(self._local) >= self.max_entries:
            self._local.popitem(last=False)
        self._local[key] = (now + self.ttl_sec, payload)
        self._local.move_to_end(key)

    async def set(self, headline: str, output: LlmVerificationOutput) -> None:
        key = self.cache_key(headline)
        payload = output.model_dump_json()
        self._put_local(key, payload, time.monotonic())
        if self.redis is not None:
            try:
                await self.redis.set(key, payload, ex=self.ttl_sec)
            except RedisError:
                pass
