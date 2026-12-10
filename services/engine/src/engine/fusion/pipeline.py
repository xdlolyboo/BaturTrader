"""Sentiment-signal fusion pipeline."""

from __future__ import annotations

from engine.config import EngineSettings
from engine.domain.bar import CanonicalBar
from engine.domain.signal import SignalEvent
from engine.fusion.attenuator import ConfidenceAttenuator
from engine.fusion.directional_filter import DirectionalFilter
from engine.fusion.noop import NoOpModifier
from engine.fusion.protocols import SentimentModifier
from engine.fusion.size_dampener import SizeDampener
from engine.state.sentiment_cache import SentimentSnapshot


class FusionPipeline:
    """Sequential pipeline of pure SentimentModifiers."""

    def __init__(self, modifiers: list[SentimentModifier] | None = None) -> None:
        self.modifiers: list[SentimentModifier] = (
            modifiers if modifiers is not None else [NoOpModifier()]
        )

    def apply(
        self,
        signal: SignalEvent,
        sentiment: SentimentSnapshot | None,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        current: SignalEvent | None = signal
        for modifier in self.modifiers:
            if current is None:
                return None
            updated = modifier.apply(current, sentiment, bar)
            if updated is None:
                return None
            if updated.venue != signal.venue or updated.source != signal.source:
                raise RuntimeError("Fusion modifier attempted to retarget venue or source")
            current = updated
        return current


def build_fusion_pipeline(settings: EngineSettings) -> FusionPipeline:
    """Build FusionPipeline according to `settings.fusion_enabled`."""
    if not settings.fusion_enabled:
        return FusionPipeline([NoOpModifier()])
    return FusionPipeline(
        [
            DirectionalFilter(
                long_min_polarity=settings.filter_long_min_polarity,
                short_max_polarity=settings.filter_short_max_polarity,
            ),
            ConfidenceAttenuator(legit_min=settings.fusion_legit_min),
            SizeDampener(legit_min=settings.fusion_legit_min),
        ]
    )
