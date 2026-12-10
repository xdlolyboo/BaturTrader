"""Bounded `client_order_id -> VenueId` fallback index."""

from __future__ import annotations

from collections import OrderedDict

from engine.domain.enums import VenueId


class IntentIndex:
    """Bounded LRU map from globally unique `client_order_id` to `VenueId`."""

    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._index: OrderedDict[str, VenueId] = OrderedDict()

    def remember(self, client_order_id: str, venue: VenueId) -> None:
        self._index[client_order_id] = venue
        self._index.move_to_end(client_order_id)
        if len(self._index) > self._max_entries:
            self._index.popitem(last=False)

    def lookup(self, client_order_id: str) -> VenueId | None:
        venue = self._index.get(client_order_id)
        if venue is not None:
            self._index.move_to_end(client_order_id)
        return venue
