"""Offline unit tests for common.bus using fakeredis."""

from __future__ import annotations

import uuid
from decimal import Decimal

import fakeredis.aioredis
import pytest

from common.bus import (
    STREAM_MAXLEN,
    ack_envelopes,
    ensure_consumer_group,
    get_stream_maxlen,
    publish_envelope,
    read_group_envelopes,
    xautoclaim_envelopes,
)
from common.contracts import MarketDataEvent, Source, make_bar_event_id


def test_stream_maxlen_is_frozen() -> None:
    assert STREAM_MAXLEN["market.bars"] == 25000
    assert STREAM_MAXLEN["orders.reports"] == 25000
    assert STREAM_MAXLEN["signals.generated"] == 10000
    assert STREAM_MAXLEN["control.emergency"] == 10000
    assert STREAM_MAXLEN["notifications.outbound"] == 5000
    assert STREAM_MAXLEN["sentiment.scores"] == 5000
    assert get_stream_maxlen("orders.requests.okx_demo") == 10000
    with pytest.raises(TypeError):
        STREAM_MAXLEN["market.bars"] = 999  # type: ignore[index]


async def test_publish_read_ack_and_xautoclaim() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    stream = "market.bars"
    group = "cg-decision"

    await ensure_consumer_group(redis, stream, group)
    # Idempotent second call
    await ensure_consumer_group(redis, stream, group)

    eid = make_bar_event_id("BTC/USDT", 1772668800000, Source.SOURCE_OKX)
    bar = MarketDataEvent(
        event_id=eid,
        symbol="BTC/USDT",
        timestamp_ms=1772668800000,
        open=Decimal(64000),
        high=Decimal(64100),
        low=Decimal(63900),
        close=Decimal(64050),
        volume=Decimal("5.5"),
        source=Source.SOURCE_OKX,
    )

    override_id = str(uuid.uuid4())
    entry_id = await publish_envelope(redis, stream, bar, event_id=override_id)
    assert entry_id

    entries = await read_group_envelopes(
        redis, stream, group, "worker-1", MarketDataEvent, count=10, block_ms=50
    )
    assert len(entries) == 1
    read_id, model = entries[0]
    assert read_id == entry_id
    assert isinstance(model, MarketDataEvent)
    assert model.symbol == "BTC/USDT"
    assert model.close == Decimal(64050)

    # Recover pending entry from worker-1 with min_idle_time_ms=0 to worker-2
    claimed = await xautoclaim_envelopes(
        redis, stream, group, "worker-2", MarketDataEvent, min_idle_time_ms=0
    )
    assert len(claimed) == 1
    assert claimed[0][0] == entry_id

    acked = await ack_envelopes(redis, stream, group, entry_id)
    assert acked == 1
