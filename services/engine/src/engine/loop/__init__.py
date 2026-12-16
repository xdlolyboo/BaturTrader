"""Engine loop, routing, isolated venue lanes, and candidate allocation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.loop.allocator import IntentAllocator
from engine.loop.lanes import VenueLane
from engine.loop.routing import (
    DROP_SOURCE_TOKENS,
    INT_TO_SOURCE,
    ORDERED_VENUES,
    SOURCE_TO_VENUE,
    STR_TO_SOURCE,
    VENUE_TO_SOURCE,
    VENUE_UNIVERSE,
    BarSource,
    VenueId,
    in_universe,
    parse_source,
    request_stream,
    source_to_venue,
    symbol_base,
    symbol_quote,
)

if TYPE_CHECKING:
    from engine.loop.engine import (
        CONTROL_EMERGENCY_STREAM,
        INBOUND_STREAMS,
        MARKET_BARS_STREAM,
        ORDERS_REPORTS_STREAM,
        SENTIMENT_SCORES_STREAM,
        EngineLoop,
    )

_LAZY_ENGINE_EXPORTS = frozenset(
    {
        "CONTROL_EMERGENCY_STREAM",
        "INBOUND_STREAMS",
        "MARKET_BARS_STREAM",
        "ORDERS_REPORTS_STREAM",
        "SENTIMENT_SCORES_STREAM",
        "EngineLoop",
    }
)


def __getattr__(name: str) -> Any:
    if name in _LAZY_ENGINE_EXPORTS:
        from engine.loop import engine as _engine_mod

        return getattr(_engine_mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CONTROL_EMERGENCY_STREAM",
    "DROP_SOURCE_TOKENS",
    "INBOUND_STREAMS",
    "INT_TO_SOURCE",
    "MARKET_BARS_STREAM",
    "ORDERED_VENUES",
    "ORDERS_REPORTS_STREAM",
    "SENTIMENT_SCORES_STREAM",
    "SOURCE_TO_VENUE",
    "STR_TO_SOURCE",
    "VENUE_TO_SOURCE",
    "VENUE_UNIVERSE",
    "BarSource",
    "EngineLoop",
    "IntentAllocator",
    "VenueId",
    "VenueLane",
    "in_universe",
    "parse_source",
    "request_stream",
    "source_to_venue",
    "symbol_base",
    "symbol_quote",
]
