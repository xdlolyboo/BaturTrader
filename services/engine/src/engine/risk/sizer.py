"""Pure Decimal position sizer in the venue's native quote currency."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection
from engine.domain.signal import SignalEvent
from engine.state.portfolio_view import PortfolioView

CENT = Decimal("0.01")
MIN_ORDER_NOTIONAL = Decimal("10.00")


def dec_str(value: Decimal, quant: Decimal = CENT) -> str:
    """Format Decimal quantized down to `quant` as a fixed-point string."""
    return format(value.quantize(quant, rounding=ROUND_DOWN), "f")


class PositionSizer:
    """Pure Decimal position sizer in the venue's native quote currency (USD or USDT)."""

    def __init__(
        self,
        base_notional: Decimal = Decimal("50.00"),
        max_notional: Decimal = Decimal("200.00"),
        min_notional: Decimal = MIN_ORDER_NOTIONAL,
    ) -> None:
        if base_notional <= Decimal(0) or max_notional < base_notional:
            raise ValueError("Invalid base_notional / max_notional configuration")
        self.base_notional = base_notional
        self.max_notional = max_notional
        self.min_notional = min_notional

    def target_notional(
        self,
        signal: SignalEvent,
        portfolio: PortfolioView,
        bar: CanonicalBar,
    ) -> Decimal:
        """Compute exact Decimal notional in the book's quote currency (USD or USDT).
        Returns Decimal('0.00') if blocked by pending locks, flat long on SELL, or below min.
        """
        if signal.venue != portfolio.venue.value:
            raise ValueError(
                f"PositionSizer venue mismatch: {signal.venue} != {portfolio.venue.value}"
            )

        if signal.direction == SignalDirection.LONG:
            if portfolio.has_pending_buy(signal.symbol):
                return Decimal("0.00")

            conf_dec = Decimal(str(round(signal.confidence, 6)))
            size_scale_raw = signal.metadata.get("size_scale", "1.0")
            size_scale = Decimal(str(size_scale_raw))

            raw_notional = self.base_notional * conf_dec * size_scale
            cap = self.max_notional
            if portfolio.buying_power_cap is not None:
                cap = min(cap, portfolio.buying_power_cap)

            clamped = min(raw_notional, cap).quantize(CENT, rounding=ROUND_DOWN)
            if clamped < self.min_notional:
                return Decimal("0.00")
            return clamped

        if signal.direction == SignalDirection.SHORT:
            if not portfolio.has_long(signal.symbol):
                return Decimal("0.00")
            held_qty = portfolio.long_qty(signal.symbol)
            position_mark_notional = (held_qty * bar.close_dec).quantize(CENT, rounding=ROUND_DOWN)
            clamped = min(position_mark_notional, self.max_notional).quantize(
                CENT, rounding=ROUND_DOWN
            )
            if clamped < self.min_notional:
                return Decimal("0.00")
            return clamped

        return Decimal("0.00")

    def size(
        self,
        signal: SignalEvent,
        portfolio: PortfolioView,
        bar: CanonicalBar,
    ) -> SignalEvent | None:
        """Attach `target_notional` (Decimal string) to `signal.metadata`, or return None if 0."""
        notional = self.target_notional(signal, portfolio, bar)
        if notional <= Decimal("0.00"):
            return None
        updated_meta = {**signal.metadata, "target_notional": dec_str(notional)}
        return signal.model_copy(update={"metadata": updated_meta})
