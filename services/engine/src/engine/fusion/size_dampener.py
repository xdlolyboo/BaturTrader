"""Decimal `size_scale` dampener/booster conditioned on sentiment verification."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection, SuggestedAction
from engine.domain.signal import SignalEvent
from engine.fusion.protocols import SentimentModifier
from engine.state.sentiment_cache import SentimentSnapshot

_TWO_DP = Decimal("0.01")


class SizeDampener(SentimentModifier):
    """Computes `metadata['size_scale']` (Decimal string) without mutating venue/source."""

    def __init__(self, legit_min: float = 0.70) -> None:
        self.legit_min = legit_min

    def apply(
        self,
        signal: SignalEvent,
        sentiment: SentimentSnapshot | None,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        scale = Decimal("1.00")
        if sentiment is not None:
            sc = sentiment.score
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
                boost = Decimal("1.00") + Decimal("0.25") * Decimal(str(round(sc.urgency_weight, 4)))
                scale = min(Decimal("1.25"), boost)
            elif opposing:
                damp = Decimal("1.00") - Decimal("0.50") * Decimal(
                    str(round(abs(sc.cryptobert_polarity), 4))
                )
                scale = max(Decimal("0.25"), damp)

        scale_str = format(scale.quantize(_TWO_DP, rounding=ROUND_DOWN), "f")
        updated_meta = {**signal.metadata, "size_scale": scale_str}
        return signal.model_copy(update={"metadata": updated_meta})
