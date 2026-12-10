"""Redis Streams bus adapters, deduplication, and deterministic IDs."""

from engine.bus.codec import (
    OrderPublisher,
    SignalPublisher,
    publish_order,
    publish_trade_signal,
    to_order_request,
    to_trade_signal,
    unwrap_envelope,
    wrap_envelope,
)
from engine.bus.dedupe import BarDeduplicator
from engine.bus.ids import ENGINE_UUID_NAMESPACE, client_order_id, signal_id

__all__ = [
    "ENGINE_UUID_NAMESPACE",
    "BarDeduplicator",
    "OrderPublisher",
    "SignalPublisher",
    "client_order_id",
    "publish_order",
    "publish_trade_signal",
    "signal_id",
    "to_order_request",
    "to_trade_signal",
    "unwrap_envelope",
    "wrap_envelope",
]
