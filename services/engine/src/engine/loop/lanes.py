"""Isolated per-venue lane holding private strategies, bar buffer, and portfolio."""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.domain.enums import VenueId
from engine.state.bar_buffer import BarBuffer
from engine.state.portfolio_view import PortfolioView
from engine.strategies.base import BaseStrategy
from engine.strategies.loader import DEFAULT_STRATEGY_MODULE, load_strategy_factory


@dataclass
class VenueLane:
    """Isolated execution book lane for a single VenueId."""

    venue: VenueId
    strategies: list[BaseStrategy] = field(default_factory=list)
    buffer: BarBuffer = field(default_factory=BarBuffer)
    portfolio: PortfolioView = field(init=False)
    halted: bool = False
    last_bar_ms: int | None = None

    def __post_init__(self) -> None:
        self.portfolio = PortfolioView(venue=self.venue)

    @classmethod
    def create(
        cls,
        venue: VenueId,
        strategy_module: str = DEFAULT_STRATEGY_MODULE,
    ) -> VenueLane:
        factory = load_strategy_factory(strategy_module)
        return cls(
            venue=venue,
            strategies=factory(),
            buffer=BarBuffer(),
        )
