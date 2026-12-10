"""Abstract protocol for sentiment-signal fusion modifiers."""

from __future__ import annotations

from abc import ABC, abstractmethod

from engine.domain.bar import CanonicalBar
from engine.domain.signal import SignalEvent
from engine.state.sentiment_cache import SentimentSnapshot


class SentimentModifier(ABC):
    """Pure modifier that may block a signal or adjust confidence/size_scale.

    Must never alter `signal.venue` or `signal.source`.
    """

    @abstractmethod
    def apply(
        self,
        signal: SignalEvent,
        sentiment: SentimentSnapshot | None,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        raise NotImplementedError
