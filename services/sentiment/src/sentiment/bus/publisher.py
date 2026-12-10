"""Fail-closed publisher wrapping SentimentScoreEvent inside StreamEnvelope."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import datetime

from redis.asyncio import Redis

from common.bus import publish_envelope
from common.contracts import CANONICAL_SYMBOL_RE, SentimentScoreEvent, SuggestedAction
from common.leader import LeaderLease
from sentiment.llm.schema import collapse_suggested_action
from sentiment.nlp.normalize import clamp_timestamp_ms

STREAM_NAME = "sentiment.scores"
STREAM_MAXLEN = 10_000


def assert_canonical_publish_symbol(symbol: str) -> None:
    """Fail closed if symbol is not canonical BASE/QUOTE or contains venue delimiters."""
    if not CANONICAL_SYMBOL_RE.match(symbol) or any(ch in symbol for ch in "@:-"):
        raise ValueError(f"non-canonical sentiment symbol: {symbol!r}")
    base, quote = symbol.split("/", 1)
    if not base or not quote:
        raise ValueError(f"non-canonical sentiment symbol: {symbol!r}")


class SymbolCooldownTracker:
    """Suppresses repeated *_IMPULSE publishes per canonical BASE during cooldown."""

    def __init__(
        self,
        cooldown_sec: int = 300,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.cooldown_sec = cooldown_sec
        self._clock = clock or time.monotonic
        self._last_impulse_at: dict[str, float] = {}

    def apply(self, symbol: str, action: SuggestedAction) -> SuggestedAction:
        """Downgrade repeated impulse for same BASE within cooldown_sec to NONE."""
        if self.cooldown_sec <= 0:
            return action
        if action not in {
            SuggestedAction.SUGGESTED_ACTION_BULLISH_IMPULSE,
            SuggestedAction.SUGGESTED_ACTION_BEARISH_IMPULSE,
        }:
            return action
        base = symbol.split("/", 1)[0].upper()
        now = self._clock()
        last = self._last_impulse_at.get(base)
        if last is not None and (now - last) < self.cooldown_sec:
            return SuggestedAction.SUGGESTED_ACTION_NONE
        self._last_impulse_at[base] = now
        return action


def build_sentiment_event(
    *,
    source_id: str,
    symbol: str,
    published_at: datetime,
    headline: str,
    raw_score: float,
    llm_verified: bool,
    legitimacy_score: float,
    urgency_weight: float,
    internal_action: str,
    now_ms: int | None = None,
) -> SentimentScoreEvent | None:
    """Construct a wire SentimentScoreEvent, returning None when internal_action is IGNORE."""
    assert_canonical_publish_symbol(symbol)
    wire_action = collapse_suggested_action(internal_action)
    if wire_action is None:
        return None
    clamped_score = max(-1.0, min(1.0, float(raw_score)))
    clamped_legit = max(0.0, min(1.0, float(legitimacy_score))) if llm_verified else 0.0
    clamped_urgency = max(0.0, min(1.0, float(urgency_weight))) if llm_verified else 0.0
    return SentimentScoreEvent(
        event_id=str(uuid.uuid4()),
        source_id=source_id,
        symbol=symbol,
        timestamp_ms=clamp_timestamp_ms(published_at, now_ms=now_ms),
        headline=headline[:500],
        raw_score=clamped_score,
        legit_flag=bool(llm_verified),
        legitimacy_score=clamped_legit,
        urgency_weight=clamped_urgency,
        llm_verified=bool(llm_verified),
        suggested_action=wire_action,
    )


async def publish_sentiment_event(
    redis: Redis,
    lease: LeaderLease | None,
    event: SentimentScoreEvent,
    *,
    is_extreme: bool = False,
    needs_llm: bool = False,
) -> str | None:
    """Publish SentimentScoreEvent inside StreamEnvelope iff lease is held and fail-closed gates pass."""
    assert_canonical_publish_symbol(event.symbol)
    if lease is None or not lease.is_leader:
        return None
    if (is_extreme or needs_llm) and not (event.llm_verified and event.legit_flag):
        return None
    return await publish_envelope(
        redis,
        STREAM_NAME,
        event,
        maxlen=STREAM_MAXLEN,
    )
