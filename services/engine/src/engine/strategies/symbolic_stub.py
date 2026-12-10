"""Public symbolic placeholder strategy (non-trading Open-Core scaffold)."""

from __future__ import annotations

from engine.domain.bar import CanonicalBar
from engine.domain.sentiment import SentimentScore
from engine.domain.signal import SignalEvent
from engine.strategies.base import BaseStrategy


class SymbolicReferenceStrategy(BaseStrategy):
    """Public open-core placeholder strategy shipped in the public GitHub repository.

    Demonstrates the BaseStrategy interface contract and O(1) per-symbol state lifecycle
    without exposing proprietary alpha formulas, thresholds, or signal weights.
    Always returns None (non-trading) unless replaced via ENGINE_STRATEGY_MODULE.
    """

    name = "symbolic_reference_stub"
    warmup_bars = 1

    def __init__(self) -> None:
        self._bars_seen: dict[str, int] = {}
        self._latest_sentiment: dict[str, SentimentScore] = {}

    def on_bar(self, bar: CanonicalBar) -> SignalEvent | None:
        self._bars_seen[bar.symbol] = self._bars_seen.get(bar.symbol, 0) + 1
        return None

    def on_sentiment(self, sentiment: SentimentScore) -> None:
        base = sentiment.base or sentiment.symbol.split("/", 1)[0].upper()
        self._latest_sentiment[base] = sentiment

    def reset_symbol(self, symbol: str) -> None:
        self._bars_seen.pop(symbol, None)

    def reset(self) -> None:
        self._bars_seen.clear()
        self._latest_sentiment.clear()


def build_symbolic_strategies() -> list[BaseStrategy]:
    """Default public GitHub factory returning a fresh non-trading symbolic stub per VenueLane."""
    return [SymbolicReferenceStrategy()]
