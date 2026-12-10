"""Abstract base class for O(1) incremental trading strategies (PUBLIC)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from engine.domain.bar import CanonicalBar
from engine.domain.sentiment import SentimentScore
from engine.domain.signal import SignalEvent


class BaseStrategy(ABC):
    """Strategy contract with zero bus, Redis, DB, or broker coupling."""

    name: str
    warmup_bars: int = 0

    @abstractmethod
    def on_bar(self, bar: CanonicalBar) -> SignalEvent | None:
        """Process one closed 1Min bar in O(1) incremental time. Must tolerate bar.volume == 0."""
        raise NotImplementedError

    @abstractmethod
    def on_sentiment(self, sentiment: SentimentScore) -> None:
        """Record latest sentiment snapshot in memory if needed. No I/O, no venue mutation."""
        raise NotImplementedError

    def reset_symbol(self, symbol: str) -> None:
        """Reset incremental indicator state for a single symbol on this lane after a bar gap."""
        return

    def reset(self) -> None:
        """Reset all symbol states on this strategy instance."""
        return
