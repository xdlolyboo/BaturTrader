"""Canonical BASE/QUOTE symbol extraction and optional quote-family expansion."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from sentiment.settings import DEFAULT_CONFIG_DIR

V1_QUOTE_FAMILIES: dict[str, tuple[str, ...]] = {
    "BTC": ("BTC/USD", "BTC/USDT"),
    "ETH": ("ETH/USD", "ETH/USDT"),
}

V1_PRIMARY_PAIR: dict[str, str] = {
    "BTC": "BTC/USD",
    "ETH": "ETH/USD",
}

VENDOR_COMPACT: dict[str, str] = {
    "BTCUSDT": "BTC/USDT",
    "ETHUSDT": "ETH/USDT",
    "BTCUSD": "BTC/USD",
    "ETHUSD": "ETH/USD",
}

VENDOR_DASHED: dict[str, str] = {
    "BTC-USDT": "BTC/USDT",
    "ETH-USDT": "ETH/USDT",
    "BTC-USD": "BTC/USD",
    "ETH-USD": "ETH/USD",
}

BASE_ALIASES: dict[str, str] = {
    "BTC": "BTC",
    "XBT": "BTC",
    "BITCOIN": "BTC",
    "ETH": "ETH",
    "ETHEREUM": "ETH",
    "ETHER": "ETH",
    "SOL": "SOL",
    "SOLANA": "SOL",
    "DOGE": "DOGE",
    "DOGECOIN": "DOGE",
}

_CASHTAG_RE = re.compile(r"\$([A-Za-z]{2,10})\b")
_PAIR_RE = re.compile(
    r"\b([A-Za-z0-9]{2,10}[/-](?:USD|USDT)|(?:BTC|ETH)(?:USD|USDT))\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"\b([A-Za-z0-9]{2,16})\b")


def load_symbol_map(path: Path | None = None) -> dict[str, Any]:
    """Load symbol alias configuration from YAML (falling back to built-in defaults)."""
    target = path or (DEFAULT_CONFIG_DIR / "symbol_map.yaml")
    if not target.exists():
        return {
            "aliases": dict(BASE_ALIASES),
            "v1_quote_families": {k: list(v) for k, v in V1_QUOTE_FAMILIES.items()},
            "v1_primary_pair": dict(V1_PRIMARY_PAIR),
        }
    return yaml.safe_load(target.read_text(encoding="utf-8")) or {}


def canonicalize_token(raw: str) -> str | None:
    """Normalize vendor/alias tokens into canonical BASE/QUOTE or BASE; reject venue-tagged tokens."""
    t = raw.strip().upper().replace(" ", "")
    if not t:
        return None
    if any(sep in t for sep in ("@", ":")):
        return None  # Reject venue-tagged tokens like ETH/USDT@okx_demo or ETH/USD:alpaca_paper
    t = t.removeprefix("$")
    if not t:
        return None
    if t in VENDOR_COMPACT:
        return VENDOR_COMPACT[t]
    if t in VENDOR_DASHED:
        return VENDOR_DASHED[t]
    if "/" in t:
        if t.count("/") != 1 or "-" in t:
            return None
        raw_base, quote = t.split("/")
        if not raw_base or not quote or not raw_base.isalnum() or not quote.isalnum():
            return None
        base = BASE_ALIASES.get(raw_base, raw_base)
        return f"{base}/{quote}"
    if "-" in t:
        if t.count("-") != 1:
            return None
        raw_base, quote = t.split("-")
        if raw_base in BASE_ALIASES and quote in {"USD", "USDT", "USDC", "EUR"}:
            return f"{BASE_ALIASES[raw_base]}/{quote}"
        return None
    if t in BASE_ALIASES:
        return BASE_ALIASES[t]
    return None


def expand_publish_symbols(
    resolved: tuple[str, ...],
    *,
    expand_quote_family: bool = True,
) -> tuple[str, ...]:
    """Resolve tokens into canonical BASE/QUOTE publish targets without per-venue duplication.

    When expand_quote_family=True (default):
        ETH / ETH/USD / ETH/USDT -> ("ETH/USD", "ETH/USDT")
    When expand_quote_family=False (single-pair mode; sufficient for Agent 3's BASE-keyed cache):
        ETH      -> ("ETH/USD",)
        ETH/USDT -> ("ETH/USDT",)
    Non-universe pairs with explicit slash pass through unchanged:
        SOL/USD  -> ("SOL/USD",)
    """
    out: list[str] = []
    seen: set[str] = set()
    for token in resolved:
        canon = canonicalize_token(token)
        if not canon:
            continue
        base = canon.split("/")[0]
        if expand_quote_family and base in V1_QUOTE_FAMILIES:
            targets: tuple[str, ...] = V1_QUOTE_FAMILIES[base]
        elif "/" in canon:
            targets = (canon,)
        elif base in V1_PRIMARY_PAIR:
            targets = (V1_PRIMARY_PAIR[base],)
        else:
            targets = ()
        for sym in targets:
            if sym not in seen:
                seen.add(sym)
                out.append(sym)
    return tuple(out)


def extract_symbols_from_doc(
    headline: str,
    body: str = "",
    vendor_symbols: tuple[str, ...] = (),
    *,
    expand_quote_family: bool = True,
) -> tuple[str, ...]:
    """Extract and canonicalize trading symbols from vendor tags, cashtags, pairs, and aliases."""
    candidates: list[str] = []

    # 1. Vendor-supplied symbols/tags
    for tok in vendor_symbols:
        canon = canonicalize_token(tok)
        if canon:
            candidates.append(canon)

    combined = f"{headline} {body[:1000]}" if body else headline

    # 2. Explicit pairs & cashtags
    for match in _PAIR_RE.finditer(combined):
        canon = canonicalize_token(match.group(1))
        if canon:
            candidates.append(canon)
    for match in _CASHTAG_RE.finditer(combined):
        canon = canonicalize_token(match.group(1))
        if canon:
            candidates.append(canon)

    # 3. Alias dictionary on headline tokens (fallback to body if headline had none)
    for match in _WORD_RE.finditer(headline):
        upper = match.group(1).upper()
        if upper in BASE_ALIASES:
            candidates.append(BASE_ALIASES[upper])

    if not candidates and body:
        for match in _WORD_RE.finditer(body[:1000]):
            upper = match.group(1).upper()
            if upper in BASE_ALIASES:
                candidates.append(BASE_ALIASES[upper])

    return expand_publish_symbols(tuple(candidates), expand_quote_family=expand_quote_family)
