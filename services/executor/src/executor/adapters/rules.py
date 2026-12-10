"""Venue asset rules, Decimal quantization, and client-order-id codec exports."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Any

from executor.domain import (
    AccountSummary,
    AssetBalance,
    ClientIDCodecs,
    OkxClientIDCodec,
    OrderType,
    PassthroughClientIDCodec,
    Position,
    RiskRejectedError,
    Venue,
    normalize_symbol,
)


@dataclass(slots=True, frozen=True)
class AssetRules:
    """Exchange symbol trading constraints (lot step, tick size, min notional)."""

    symbol: str
    vendor_symbol: str
    tradable: bool
    fractionable: bool
    shortable: bool
    min_order_size: Decimal
    min_trade_increment: Decimal
    price_increment: Decimal
    min_notional: Decimal


class AssetCatalog:
    """In-memory cache of AssetRules keyed by canonical symbol."""

    def __init__(self) -> None:
        self._rules: dict[str, AssetRules] = {}

    def get(self, symbol: str) -> AssetRules | None:
        return self._rules.get(normalize_symbol(symbol))

    def put(self, rules: AssetRules) -> None:
        self._rules[normalize_symbol(rules.symbol)] = rules

    def all(self) -> list[AssetRules]:
        return list(self._rules.values())


def quantize_down(value: Decimal, step: Decimal) -> Decimal:
    """Quantize a positive Decimal down (ROUND_DOWN) to an exact multiple of step."""
    if step <= Decimal(0):
        return value
    units = (value / step).to_integral_value(rounding=ROUND_DOWN)
    result = units * step
    return result.normalize() if result != Decimal(0) else Decimal(0)


def quantize_and_validate(
    rules: AssetRules,
    order_type: OrderType,
    qty: Decimal | None,
    notional: Decimal | None,
    limit_price: Decimal | None,
    ref_price: Decimal,
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """Quantize qty/limit_price to AssetRules and validate min_order_size & min_notional."""
    if not rules.tradable:
        raise RiskRejectedError("RISK_LOT_SIZE", f"{rules.symbol} is not tradable")

    q_price: Decimal | None = None
    if order_type == OrderType.LIMIT:
        if limit_price is None or limit_price <= Decimal(0):
            raise RiskRejectedError("RISK_INVALID", "LIMIT order requires positive limit_price")
        q_price = quantize_down(limit_price, rules.price_increment)
        if q_price <= Decimal(0):
            raise RiskRejectedError(
                "RISK_LOT_SIZE", f"Quantized limit price <= 0 for {rules.symbol}"
            )

    effective_price = q_price if q_price is not None else ref_price
    q_qty: Decimal | None = None
    q_notional: Decimal | None = None

    if qty is not None:
        q_qty = quantize_down(qty, rules.min_trade_increment)
        if q_qty < rules.min_order_size:
            raise RiskRejectedError(
                "RISK_LOT_SIZE", f"qty {q_qty} < min_order_size {rules.min_order_size}"
            )
        est_notional = q_qty * effective_price
        if est_notional < rules.min_notional:
            raise RiskRejectedError(
                "RISK_LOT_SIZE",
                f"estimated notional {est_notional} < min_notional {rules.min_notional}",
            )
    elif notional is not None:
        q_notional = notional.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if q_notional < rules.min_notional:
            raise RiskRejectedError(
                "RISK_LOT_SIZE", f"notional {q_notional} < min_notional {rules.min_notional}"
            )
        if order_type == OrderType.LIMIT and effective_price > Decimal(0):
            q_qty = quantize_down(q_notional / effective_price, rules.min_trade_increment)
            q_notional = None
            if q_qty < rules.min_order_size:
                raise RiskRejectedError(
                    "RISK_LOT_SIZE",
                    f"converted limit qty {q_qty} < min_order_size {rules.min_order_size}",
                )
    else:
        raise RiskRejectedError("RISK_INVALID", "Either quantity or notional is required")

    return q_qty, q_notional, q_price


async def compute_cex_positions(
    venue: Venue,
    assets: list[AssetBalance],
    price_repo: Any,
    order_store: Any,
    *,
    quote_assets: frozenset[str] = frozenset({"USDT", "USD", "USDC"}),
) -> list[Position]:
    """Compute mark-to-market spot positions for a CEX venue from non-quote balances."""
    positions: list[Position] = []
    source = venue.candle_source
    quote = venue.quote_currency
    for asset in assets:
        if asset.asset in quote_assets or asset.total <= Decimal(0):
            continue
        sym = f"{asset.asset}/{quote}"
        px, _ = await price_repo.get_last_price_allow_stale(sym, source)
        avg_entry = await order_store.get_avg_entry_price(venue, sym, fallback=px)
        mv = asset.total * px
        positions.append(
            Position(
                venue=venue,
                symbol=sym,
                qty=asset.total,
                avg_entry_price=avg_entry,
                market_price=px,
                market_value=mv,
                unrealized_pnl=(px - avg_entry) * asset.total,
            )
        )
    return positions


async def compute_cex_account_summary(
    venue: Venue,
    assets: list[AssetBalance],
    price_repo: Any,
    order_store: Any,
) -> AccountSummary:
    """Compute MTM equity, cash, buying power, and daily/weekly PnL for a CEX spot book."""
    quote = venue.quote_currency
    by_asset = {a.asset: a for a in assets}
    quote_bal = by_asset.get(
        quote, AssetBalance(asset=quote, available=Decimal(0), locked=Decimal(0))
    )
    positions = await compute_cex_positions(venue, assets, price_repo, order_store)
    non_quote_mv = sum((p.market_value for p in positions), Decimal(0))
    unrealized = sum((p.unrealized_pnl for p in positions), Decimal(0))
    equity = quote_bal.total + non_quote_mv
    pnl_today, pnl_week = await order_store.get_pnl_metrics(venue, current_equity=equity)
    return AccountSummary(
        venue=venue,
        quote_currency=quote,
        equity=equity,
        cash=quote_bal.total,
        buying_power=quote_bal.available,
        non_marginable_buying_power=quote_bal.available,
        unrealized_pnl=unrealized,
        realized_pnl_today=pnl_today,
        realized_pnl_week=pnl_week,
    )


__all__ = [
    "AssetCatalog",
    "AssetRules",
    "ClientIDCodecs",
    "OkxClientIDCodec",
    "PassthroughClientIDCodec",
    "compute_cex_account_summary",
    "compute_cex_positions",
    "quantize_and_validate",
    "quantize_down",
]
