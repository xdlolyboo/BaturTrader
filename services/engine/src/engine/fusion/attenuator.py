"""Confidence attenuator / booster conditioned on sentiment alignment."""

from __future__ import annotations

from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection, SuggestedAction
from engine.domain.signal import SignalEvent
from engine.fusion.protocols import SentimentModifier
from engine.state.sentiment_cache import SentimentSnapshot


class ConfidenceAttenuator(SentimentModifier):
    """Scales signal confidence in [0.05, 1.0] based on sentiment alignment and verification."""

    def __init__(self, legit_min: float = 0.70) -> None:
        self.legit_min = legit_min

    def apply(
        self,
        signal: SignalEvent,
        sentiment: SentimentSnapshot | None,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        if sentiment is None:
            return signal

        sc = sentiment.score
        conf = signal.confidence
        aligned_impulse = (
            signal.direction == SignalDirection.LONG
            and sc.suggested_action == SuggestedAction.BULLISH_IMPULSE
        ) or (
            signal.direction == SignalDirection.SHORT
            and sc.suggested_action == SuggestedAction.BEARISH_IMPULSE
        )
        opposing = (
            signal.direction == SignalDirection.LONG and sc.cryptobert_polarity < 0.0
        ) or (
            signal.direction == SignalDirection.SHORT and sc.cryptobert_polarity > 0.0
        )

        if aligned_impulse and sc.llm_verified and sc.legitimacy_score >= self.legit_min:
            new_conf = min(1.0, conf * (1.0 + 0.2 * sc.urgency_weight))
        elif opposing:
            new_conf = max(0.05, conf * (1.0 - 0.5 * abs(sc.cryptobert_polarity)))
        else:
            new_conf = conf

        return signal.model_copy(update={"confidence": round(max(0.0, min(1.0, new_conf)), 6)})
