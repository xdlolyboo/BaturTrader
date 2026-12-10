"""Per-(venue, symbol) max-confidence candidate selector."""

from __future__ import annotations

from engine.domain.enums import SignalDirection, VenueId
from engine.domain.signal import SignalEvent


class IntentAllocator:
    """Selects at most one actionable SignalEvent per (venue, symbol) per bar."""

    def pick(
        self,
        venue: VenueId,
        symbol: str,
        candidates: list[SignalEvent],
    ) -> SignalEvent | None:
        eligible = [
            c
            for c in candidates
            if c.venue == venue.value
            and c.symbol == symbol
            and c.direction in (SignalDirection.LONG, SignalDirection.SHORT)
        ]
        if not eligible:
            return None
        return max(eligible, key=lambda s: (s.confidence, s.strategy_name))
