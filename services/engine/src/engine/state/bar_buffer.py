"""Per-(venue, symbol) bar buffer with gap and out-of-order detection."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Literal

from engine.domain.bar import CanonicalBar
from engine.domain.enums import VenueId

AcceptStatus = Literal["ACCEPTED", "DUPLICATE_OR_OOO", "GAP_RESET"]


@dataclass
class _SymbolSeries:
    bars: deque[CanonicalBar]
    last_ts_ms: int | None = None
    count: int = 0


@dataclass
class BarBuffer:
    """Isolated per-venue bar history, warmup counter, and gap/OOO detector."""

    max_bars: int = 256
    _series: dict[tuple[VenueId, str], _SymbolSeries] = field(default_factory=dict)

    def _get_series(self, venue: VenueId, symbol: str) -> _SymbolSeries:
        key = (venue, symbol)
        series = self._series.get(key)
        if series is None:
            series = _SymbolSeries(bars=deque(maxlen=self.max_bars))
            self._series[key] = series
        return series

    def accept(
        self,
        venue: VenueId,
        bar: CanonicalBar,
        bar_interval_ms: int = 60_000,
    ) -> AcceptStatus:
        """Accept a bar into `(venue, bar.symbol)` buffer and detect OOO/gaps."""
        series = self._get_series(venue, bar.symbol)
        if series.last_ts_ms is None:
            series.last_ts_ms = bar.timestamp
            series.count = 1
            series.bars.append(bar)
            return "ACCEPTED"

        if bar.timestamp <= series.last_ts_ms:
            return "DUPLICATE_OR_OOO"

        delta = bar.timestamp - series.last_ts_ms
        series.last_ts_ms = bar.timestamp
        series.bars.append(bar)

        if delta > bar_interval_ms:
            series.count = 1
            return "GAP_RESET"

        series.count += 1
        return "ACCEPTED"

    def count(self, venue: VenueId, symbol: str) -> int:
        series = self._series.get((venue, symbol))
        return series.count if series is not None else 0

    def last_timestamp(self, venue: VenueId, symbol: str) -> int | None:
        series = self._series.get((venue, symbol))
        return series.last_ts_ms if series is not None else None

    def recent_bars(self, venue: VenueId, symbol: str) -> list[CanonicalBar]:
        series = self._series.get((venue, symbol))
        return list(series.bars) if series is not None else []
