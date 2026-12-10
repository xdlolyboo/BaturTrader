"""Deterministic UUIDv5 generators for signals and globally unique client order IDs."""

from __future__ import annotations

import uuid

ENGINE_UUID_NAMESPACE = uuid.UUID("9e4c0b1a-7d2f-4a11-9c33-ba7e00000001")


def signal_id(
    venue: str,
    symbol: str,
    bar_ts: int,
    direction: str,
    strategy_name: str,
) -> str:
    """Deterministic UUIDv5 for TradeSignalEvent.event_id and strategy_signals.signal_id."""
    name = f"sig|{venue}|{symbol}|{bar_ts}|{direction}|{strategy_name}"
    return str(uuid.uuid5(ENGINE_UUID_NAMESPACE, name))


def client_order_id(
    venue: str,
    symbol: str,
    bar_ts: int,
    direction: str,
    strategy_name: str,
) -> str:
    """Deterministic UUIDv5 for OrderRequestEvent.client_order_id (globally unique via venue)."""
    name = f"{venue}|{symbol}|{bar_ts}|{direction}|{strategy_name}"
    return str(uuid.uuid5(ENGINE_UUID_NAMESPACE, name))
