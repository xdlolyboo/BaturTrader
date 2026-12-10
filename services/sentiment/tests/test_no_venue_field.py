"""Offline tests verifying SentimentScoreEvent and payload contain NO venue field."""

from __future__ import annotations

import json
import uuid

import fakeredis.aioredis
import pytest

from common.contracts import (
    CANONICAL_SYMBOL_RE,
    SentimentScoreEvent,
    StreamEnvelope,
    SuggestedAction,
)
from sentiment.bus.publisher import STREAM_NAME, publish_sentiment_event


class _LeaderStub:
    is_leader = True


def test_sentiment_score_event_has_no_venue_field() -> None:
    assert "venue" not in SentimentScoreEvent.model_fields
    event = SentimentScoreEvent(
        event_id=str(uuid.uuid4()),
        source_id="rss:coindesk:abc123",
        symbol="ETH/USD",
        timestamp_ms=1772668830000,
        headline="SEC approves spot ETH ETFs",
        raw_score=0.89,
        legit_flag=True,
        legitimacy_score=0.95,
        urgency_weight=0.80,
        llm_verified=True,
        suggested_action=SuggestedAction.SUGGESTED_ACTION_BULLISH_IMPULSE,
    )
    payload = json.loads(event.model_dump_json())
    assert "venue" not in payload
    assert CANONICAL_SYMBOL_RE.match(event.symbol)

    envelope = StreamEnvelope.wrap(event)
    assert envelope.venue == ""
    assert CANONICAL_SYMBOL_RE.match(envelope.symbol)
    assert "venue" not in json.loads(envelope.payload)
    assert envelope.unwrap() == event


@pytest.mark.asyncio
async def test_publish_sentiment_event_writes_envelope_without_venue() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    event = SentimentScoreEvent(
        event_id=str(uuid.uuid4()),
        source_id="rss:coindesk:xyz",
        symbol="BTC/USDT",
        timestamp_ms=1772668830000,
        headline="Bitcoin institutional adoption",
        raw_score=0.42,
        legit_flag=False,
        legitimacy_score=0.0,
        urgency_weight=0.0,
        llm_verified=False,
        suggested_action=SuggestedAction.SUGGESTED_ACTION_NONE,
    )
    msg_id = await publish_sentiment_event(redis, _LeaderStub(), event)  # type: ignore[arg-type]
    assert msg_id is not None

    entries = await redis.xrange(STREAM_NAME, "-", "+")
    assert len(entries) == 1
    _entry_id, fields = entries[0]
    assert fields["schema"] == "baturtrade.v1.SentimentScoreEvent"
    assert fields["symbol"] == "BTC/USDT"
    assert fields["venue"] == ""
    inner = json.loads(fields["payload"])
    assert "venue" not in inner
    await redis.aclose()
