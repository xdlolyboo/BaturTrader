"""Offline tests for optional quote-family expansion (never per-venue fan-out)."""

from __future__ import annotations

from sentiment.nlp.symbol_tagger import expand_publish_symbols


def test_quote_family_expansion_enabled() -> None:
    assert expand_publish_symbols(("ETH",), expand_quote_family=True) == ("ETH/USD", "ETH/USDT")
    assert expand_publish_symbols(("ETH/USDT",), expand_quote_family=True) == (
        "ETH/USD",
        "ETH/USDT",
    )


def test_quote_family_expansion_disabled_single_pair() -> None:
    assert expand_publish_symbols(("ETH",), expand_quote_family=False) == ("ETH/USD",)
    assert expand_publish_symbols(("ETH/USDT",), expand_quote_family=False) == ("ETH/USDT",)


def test_non_universe_explicit_pair_passes_through() -> None:
    assert expand_publish_symbols(("SOL/USD",), expand_quote_family=True) == ("SOL/USD",)


def test_multi_asset_expansion_has_no_venue_duplication() -> None:
    syms = expand_publish_symbols(("BTC", "ETH"), expand_quote_family=True)
    assert syms == ("BTC/USD", "BTC/USDT", "ETH/USD", "ETH/USDT")
    assert len(syms) == 4
