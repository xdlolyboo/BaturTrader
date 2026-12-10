"""Canonical venue catalog, aliases, flatten suffix mapping, and command regexes."""

from __future__ import annotations

import re
from typing import Final

from common.contracts import Venue

VenueId = Venue

CANONICAL_VENUES: Final[tuple[VenueId, ...]] = (
    "alpaca_paper",
    "binance_testnet",
    "bybit_testnet",
    "okx_demo",
)

VENUE_SHORT_MAP: Final[dict[VenueId, str]] = {
    "alpaca_paper": "alp",
    "binance_testnet": "bin",
    "bybit_testnet": "byb",
    "okx_demo": "okx",
}

VENUE_ALIAS_MAP: Final[dict[str, VenueId]] = {
    "alpaca": "alpaca_paper",
    "alpaca_paper": "alpaca_paper",
    "binance": "binance_testnet",
    "binance_testnet": "binance_testnet",
    "bybit": "bybit_testnet",
    "bybit_testnet": "bybit_testnet",
    "okx": "okx_demo",
    "okx_demo": "okx_demo",
}

VENUE_QUOTE_CURRENCY: Final[dict[VenueId, str]] = {
    "alpaca_paper": "USD",
    "binance_testnet": "USDT",
    "bybit_testnet": "USDT",
    "okx_demo": "USDT",
}

SOURCE_TO_VENUE: Final[dict[str, VenueId]] = {
    "ALPACA": "alpaca_paper",
    "BINANCE": "binance_testnet",
    "BYBIT": "bybit_testnet",
    "OKX": "okx_demo",
}

VENUE_TO_SOURCE: Final[dict[VenueId, str]] = {v: k for k, v in SOURCE_TO_VENUE.items()}

PREFIXED_CMD_RE: Final[re.Pattern[str]] = re.compile(
    r"^/(?P<venue>[a-z0-9_]+)-(?P<noun>assets|positions|orders|pnl|last-10-actions|last_10_actions|status)(?:@[A-Za-z0-9_]+)?$",
    re.IGNORECASE,
)


def parse_venue_token(raw: str | None) -> VenueId | None:
    """Resolve a user-supplied venue token or alias to a canonical paper VenueId."""
    if not raw:
        return None
    return VENUE_ALIAS_MAP.get(raw.strip().lower())


def parse_prefixed_command(text: str | None) -> tuple[str, str] | None:
    """Parse `/<venue>-<noun>` into `(raw_venue_token, normalized_noun)` or None."""
    if not text:
        return None
    match = PREFIXED_CMD_RE.match(text.strip())
    if not match:
        return None
    raw_venue = match.group("venue")
    noun = match.group("noun").lower().replace("_", "-")
    return raw_venue, noun
