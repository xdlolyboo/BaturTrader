"""Directional sentiment filter blocking strongly opposing entries."""

from __future__ import annotations

from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection
from engine.domain.signal import SignalEvent
from engine.fusion.protocols import SentimentModifier
from engine.state.sentiment_cache import SentimentSnapshot


class DirectionalFilter(SentimentModifier):
    """Blocks LONG when polarity < long_min_polarity, or SHORT when polarity > short_max_polarity."""

    def __init__(
        self,
        long_min_polarity: float = -0.25,
        short_max_polarity: float = 0.25,
    ) -> None:
        self.long_min_polarity = long_min_polarity
        self.short_max_polarity = short_max_polarity

    def apply(
        self,
        signal: SignalEvent,
        sentiment: SentimentSnapshot | None,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        if sentiment is None:
            return signal
        polarity = sentiment.score.cryptobert_polarity
        if signal.direction == SignalDirection.LONG and polarity < self.long_min_polarity:
            return None
        if signal.direction == SignalDirection.SHORT and polarity > self.short_max_polarity:
            return None
        return signal
