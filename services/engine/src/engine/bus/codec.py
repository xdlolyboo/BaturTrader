"""StreamEnvelope <-> domain adapters and Redis Stream publishers."""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any, cast

import orjson
import redis.asyncio as redis
from common.bus import get_stream_maxlen
from common.contracts import (
    ContractModel,
    OrderRequestEvent,
    RiskParameters,
    StreamEnvelope,
    TradeSignalEvent,
)

from engine.bus.ids import client_order_id
from engine.domain.enums import SignalDirection, VenueId
from engine.domain.signal import SignalEvent
from engine.loop.routing import request_stream

SIGNALS_TRADE_STREAM = "signals.trade"


def to_order_request(
    signal: SignalEvent,
    venue: str,
    *,
    max_deviation_bps: int = 50,
    timestamp_ms: int | None = None,
) -> OrderRequestEvent:
    """Convert a sized SignalEvent into a venue-tagged `common.contracts.OrderRequestEvent`."""
    if signal.venue != venue:
        raise ValueError(f"Signal venue {signal.venue!r} != publish venue {venue!r}")

    notional_dec = Decimal(str(signal.metadata["target_notional"]))
    oid = client_order_id(
        venue=venue,
        symbol=signal.symbol,
        bar_ts=signal.bar_timestamp,
        direction=signal.direction.value,
        strategy_name=signal.strategy_name,
    )
    action = "BUY" if signal.direction == SignalDirection.LONG else "SELL"
    ts_ms = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)

    return OrderRequestEvent(
        event_id=oid,
        client_order_id=oid,
        signal_id=signal.signal_id,
        venue=venue,  # type: ignore[arg-type]
        symbol=signal.symbol,
        action=action,  # type: ignore[arg-type]
        order_type="MARKET",  # type: ignore[arg-type]
        quantity=None,
        notional=notional_dec,
        limit_price=None,
        time_in_force="GTC",  # type: ignore[arg-type]
        timestamp_ms=ts_ms,
        risk_parameters=RiskParameters(
            max_notional=notional_dec,
            max_deviation_bps=max_deviation_bps,
            reduce_only=False,
            kill_switch_exempt=False,
        ),
    )


def to_trade_signal(signal: SignalEvent) -> TradeSignalEvent:
    """Convert an in-process SignalEvent into `common.contracts.TradeSignalEvent`."""
    oid = client_order_id(
        venue=signal.venue,
        symbol=signal.symbol,
        bar_ts=signal.bar_timestamp,
        direction=signal.direction.value,
        strategy_name=signal.strategy_name,
    )
    return TradeSignalEvent(
        event_id=signal.signal_id,
        strategy_name=signal.strategy_name,
        venue=signal.venue,  # type: ignore[arg-type]
        symbol=signal.symbol,
        timestamp_ms=signal.bar_timestamp,
        direction=signal.direction.value,  # type: ignore[arg-type]
        confidence=round(float(signal.confidence), 6),
        bar_event_id=signal.bar_event_id,
        metadata_json=orjson.dumps(
            {
                **signal.metadata,
                "venue": signal.venue,
                "source": signal.source,
                "client_order_id": oid,
            }
        ).decode(),
    )


def wrap_envelope(event: ContractModel) -> StreamEnvelope:
    """Wrap any contract event in `common.contracts.StreamEnvelope`."""
    return StreamEnvelope.wrap(event)


def unwrap_envelope(fields: dict[str | bytes, str | bytes]) -> ContractModel:
    """Validate Redis stream entry fields and unwrap inner contract model."""
    decoded = {
        (k.decode("utf-8") if isinstance(k, bytes) else str(k)): (
            v.decode("utf-8") if isinstance(v, bytes) else str(v)
        )
        for k, v in fields.items()
    }
    return StreamEnvelope.model_validate(decoded).unwrap()


async def publish_order(r: redis.Redis, venue: VenueId, ev: OrderRequestEvent) -> str:
    """Publish OrderRequestEvent strictly to `orders.requests.{venue}`."""
    if ev.venue != venue.value:
        raise ValueError(f"Refusing publish: order.venue={ev.venue!r} != lane venue={venue.value!r}")
    stream = request_stream(venue)
    if stream == "orders.requests":
        raise ValueError("Legacy stream 'orders.requests' is forbidden")

    envelope = StreamEnvelope.wrap(ev)
    maxlen = get_stream_maxlen(stream) or 10_000
    entry_id = await r.xadd(
        stream,
        cast(dict[Any, Any], envelope.to_redis_fields()),
        maxlen=maxlen,
        approximate=True,
    )
    return entry_id.decode("utf-8") if isinstance(entry_id, bytes) else str(entry_id)


async def publish_trade_signal(r: redis.Redis, ev: TradeSignalEvent) -> str:
    """Publish TradeSignalEvent to `signals.trade`."""
    envelope = StreamEnvelope.wrap(ev)
    maxlen = get_stream_maxlen(SIGNALS_TRADE_STREAM) or 50_000
    entry_id = await r.xadd(
        SIGNALS_TRADE_STREAM,
        cast(dict[Any, Any], envelope.to_redis_fields()),
        maxlen=maxlen,
        approximate=True,
    )
    return entry_id.decode("utf-8") if isinstance(entry_id, bytes) else str(entry_id)


class OrderPublisher:
    """Redis Streams publisher for per-venue OrderRequestEvents."""

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client

    async def publish(self, venue: VenueId, order: OrderRequestEvent) -> str:
        return await publish_order(self._redis, venue, order)


class SignalPublisher:
    """Redis Streams publisher for TradeSignalEvents."""

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client

    async def publish(self, signal: TradeSignalEvent) -> str:
        return await publish_trade_signal(self._redis, signal)
