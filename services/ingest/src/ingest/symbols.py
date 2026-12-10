"""Vendor <-> canonical BASE/QUOTE symbol mappings for all supported venues."""

from __future__ import annotations

CANONICAL_BY_VENDOR: dict[str, dict[str, str]] = {
    "ALPACA": {"BTC/USD": "BTC/USD", "ETH/USD": "ETH/USD"},
    "BINANCE": {"BTCUSDT": "BTC/USDT", "ETHUSDT": "ETH/USDT"},
    "BYBIT": {"BTCUSDT": "BTC/USDT", "ETHUSDT": "ETH/USDT"},
    "OKX": {"BTC-USDT": "BTC/USDT", "ETH-USDT": "ETH/USDT"},
}

VENDOR_BY_CANONICAL: dict[str, dict[str, str]] = {
    source: {canonical: vendor for vendor, canonical in mapping.items()}
    for source, mapping in CANONICAL_BY_VENDOR.items()
}

COINGECKO_ID_BY_SYMBOL: dict[str, str] = {
    "BTC/USD": "bitcoin",
    "BTC/USDT": "bitcoin",
    "ETH/USD": "ethereum",
    "ETH/USDT": "ethereum",
}


def to_canonical(source: str, vendor_symbol: str) -> str:
    """Translate a vendor-native symbol into canonical `BASE/QUOTE`."""
    mapping = CANONICAL_BY_VENDOR.get(source)
    if mapping is None:
        raise ValueError(f"unknown ingest source {source!r}")
    mapped = mapping.get(vendor_symbol)
    if mapped is None:
        raise ValueError(f"unknown {source} vendor symbol {vendor_symbol!r}")
    return mapped


def to_vendor(source: str, canonical_symbol: str) -> str:
    """Translate a canonical `BASE/QUOTE` symbol into a vendor-native symbol."""
    mapping = VENDOR_BY_CANONICAL.get(source)
    if mapping is None:
        raise ValueError(f"unknown ingest source {source!r}")
    mapped = mapping.get(canonical_symbol)
    if mapped is None:
        raise ValueError(f"unknown {source} canonical symbol {canonical_symbol!r}")
    return mapped


def coingecko_ids_for_symbols(symbols: list[str]) -> list[str]:
    """Map canonical symbols to deduplicated CoinGecko coin IDs."""
    seen: set[str] = set()
    ids: list[str] = []
    for sym in symbols:
        cg_id = COINGECKO_ID_BY_SYMBOL.get(sym)
        if cg_id and cg_id not in seen:
            seen.add(cg_id)
            ids.append(cg_id)
    return ids
