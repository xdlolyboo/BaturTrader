"""Source-to-venue routing, universe definitions, and stream naming."""

from __future__ import annotations

from enum import IntEnum

from common.contracts import Source
from engine.domain.enums import BarSource, VenueId

ORDERED_VENUES: tuple[VenueId, ...] = (
    VenueId.ALPACA_PAPER,
    VenueId.BINANCE_TESTNET,
    VenueId.BYBIT_TESTNET,
    VenueId.OKX_DEMO,
)

INT_TO_SOURCE: dict[int, BarSource] = {
    int(Source.SOURCE_ALPACA): BarSource.ALPACA,
    int(Source.SOURCE_BINANCE): BarSource.BINANCE,
    int(Source.SOURCE_BYBIT): BarSource.BYBIT,
    int(Source.SOURCE_OKX): BarSource.OKX,
}

STR_TO_SOURCE: dict[str, BarSource] = {
    "1": BarSource.ALPACA,
    "ALPACA": BarSource.ALPACA,
    "SOURCE_ALPACA": BarSource.ALPACA,
    "5": BarSource.BINANCE,
    "BINANCE": BarSource.BINANCE,
    "SOURCE_BINANCE": BarSource.BINANCE,
    "6": BarSource.BYBIT,
    "BYBIT": BarSource.BYBIT,
    "SOURCE_BYBIT": BarSource.BYBIT,
    "7": BarSource.OKX,
    "OKX": BarSource.OKX,
    "SOURCE_OKX": BarSource.OKX,
}

DROP_SOURCE_TOKENS: frozenset[str] = frozenset(
    {
        "0",
        "SOURCE_UNSPECIFIED",
        "UNSPECIFIED",
        "2",
        "SOURCE_COINGECKO",
        "COINGECKO",
        "3",
        "SOURCE_INTERNAL",
        "INTERNAL",
        "4",
        "SOURCE_SENTIMENT",
        "SENTIMENT",
        "ALPACA_PAPER",
        "BINANCE_TESTNET",
        "BYBIT_TESTNET",
        "OKX_DEMO",
    }
)

SOURCE_TO_VENUE: dict[BarSource, VenueId] = {
    BarSource.ALPACA: VenueId.ALPACA_PAPER,
    BarSource.BINANCE: VenueId.BINANCE_TESTNET,
    BarSource.BYBIT: VenueId.BYBIT_TESTNET,
    BarSource.OKX: VenueId.OKX_DEMO,
}

VENUE_TO_SOURCE: dict[VenueId, BarSource] = {v: k for k, v in SOURCE_TO_VENUE.items()}

VENUE_UNIVERSE: dict[VenueId, frozenset[str]] = {
    VenueId.ALPACA_PAPER: frozenset({"BTC/USD", "ETH/USD"}),
    VenueId.BINANCE_TESTNET: frozenset({"BTC/USDT", "ETH/USDT"}),
    VenueId.BYBIT_TESTNET: frozenset({"BTC/USDT", "ETH/USDT"}),
    VenueId.OKX_DEMO: frozenset({"BTC/USDT", "ETH/USDT"}),
}


def parse_source(raw: Source | IntEnum | int | str | None) -> BarSource | None:
    """Normalize Source IntEnum, int (1,5,6,7), numeric str, SOURCE_* name, or short name."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (Source, IntEnum, int)):
        return INT_TO_SOURCE.get(int(raw))
    key = str(raw).strip().upper()
    if key in DROP_SOURCE_TOKENS:
        return None
    return STR_TO_SOURCE.get(key)


def source_to_venue(source: BarSource) -> VenueId:
    """Map canonical BarSource 1:1 to its isolated VenueId."""
    return SOURCE_TO_VENUE[source]


def request_stream(venue: VenueId | str) -> str:
    """Return the exclusive outbound order request stream for `venue`."""
    v = venue.value if isinstance(venue, VenueId) else str(venue)
    if not v or v not in {item.value for item in VenueId}:
        raise ValueError(f"Unknown venue for request stream: {venue!r}")
    return f"orders.requests.{v}"


def symbol_base(symbol: str) -> str:
    """Extract canonical base asset (e.g. 'BTC/USDT' -> 'BTC')."""
    clean = symbol.split("@", 1)[0].strip()
    return clean.split("/", 1)[0].upper()


def symbol_quote(symbol: str) -> str:
    """Extract canonical quote currency (e.g. 'BTC/USDT' -> 'USDT')."""
    clean = symbol.split("@", 1)[0].strip()
    parts = clean.split("/", 1)
    return parts[1].upper() if len(parts) == 2 else ""


def in_universe(
    venue: VenueId,
    symbol: str,
    custom_universe: dict[VenueId, frozenset[str]] | None = None,
) -> bool:
    """Return True if `symbol` belongs to `venue`'s configured trading universe."""
    table = custom_universe if custom_universe is not None else VENUE_UNIVERSE
    return symbol in table.get(venue, frozenset())
