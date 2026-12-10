"""No-op sentiment fusion modifier (default when FUSION_ENABLED=false)."""

from __future__ import annotations

from engine.domain.bar import CanonicalBar
from engine.domain.signal import SignalEvent
from engine.fusion.protocols import SentimentModifier
from engine.state.sentiment_cache import SentimentSnapshot


class NoOpModifier(SentimentModifier):
    """Identity modifier leaving signal confidence and size_scale unchanged."""

    def apply(
        self,
        signal: SignalEvent,
        sentiment: SentimentSnapshot | None,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        if "size_scale" not in signal.metadata:
            return signal.model_copy(update={"metadata": {**signal.metadata, "size_scale": "1.0"}})
        return signal
