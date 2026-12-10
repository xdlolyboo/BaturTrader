"""Shared base-asset-keyed TTL cache for Agent 5 sentiment scores."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from engine.domain.sentiment import SentimentScore
from engine.loop.routing import symbol_base


@dataclass(frozen=True, slots=True)
class SentimentSnapshot:
    score: SentimentScore
    received_at_mono: float


@dataclass
class SentimentTtlCache:
    """One shared cache keyed by canonical base asset ('BTC', 'ETH')."""

    ttl_sec: int = 900
    clock: Callable[[], float] = time.monotonic
    _entries: dict[str, SentimentSnapshot] = field(default_factory=dict)

    def put(self, score: SentimentScore) -> None:
        base = (score.base or symbol_base(score.symbol)).upper()
        if not base or base == "UNKNOWN":
            return
        self._entries[base] = SentimentSnapshot(
            score=score,
            received_at_mono=self.clock(),
        )

    def get_by_base(self, base: str) -> SentimentSnapshot | None:
        key = base.strip().upper()
        snap = self._entries.get(key)
        if snap is None:
            return None
        if (self.clock() - snap.received_at_mono) > self.ttl_sec:
            self._entries.pop(key, None)
            return None
        return snap

    def get_by_symbol(self, symbol: str) -> SentimentSnapshot | None:
        return self.get_by_base(symbol_base(symbol))

    def clear(self) -> None:
        self._entries.clear()
