"""Offline tests for canonical BASE/QUOTE symbol normalization and venue-tag rejection."""

from __future__ import annotations

from sentiment.nlp.symbol_tagger import canonicalize_token, extract_symbols_from_doc


def test_vendor_compact_and_dashed_canonicalize() -> None:
    assert canonicalize_token("BTCUSDT") == "BTC/USDT"
    assert canonicalize_token("BTC-USDT") == "BTC/USDT"
    assert canonicalize_token("BTC/USDT") == "BTC/USDT"
    assert canonicalize_token("ETHUSD") == "ETH/USD"
    assert canonicalize_token("ETH-USD") == "ETH/USD"
    assert canonicalize_token("XBT") == "BTC"
    assert canonicalize_token("$BTC") == "BTC"
    assert canonicalize_token("Bitcoin") == "BTC"


def test_venue_tagged_tokens_rejected() -> None:
    assert canonicalize_token("ETH/USDT@okx_demo") is None
    assert canonicalize_token("ETH/USD:alpaca_paper") is None
    assert canonicalize_token("BTC/USDT@binance_testnet") is None


def test_extract_symbols_from_doc_never_emits_compact_or_dashed() -> None:
    syms = extract_symbols_from_doc(
        "BTCUSDT breaks out as OKX lists ETH-USDT perpetuals",
        expand_quote_family=True,
    )
    assert syms == ("BTC/USD", "BTC/USDT", "ETH/USD", "ETH/USDT")
    for sym in syms:
        assert "/" in sym
        assert "-" not in sym
        assert "@" not in sym
        assert ":" not in sym
