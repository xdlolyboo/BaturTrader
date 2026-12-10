"""Tests for `parse_source`, `source_to_venue`, universe routing, and forbidden streams."""

from __future__ import annotations

import pytest

from common.contracts import Source
from engine.domain.enums import BarSource, VenueId
from engine.loop.routing import (
    in_universe,
    parse_source,
    request_stream,
    source_to_venue,
    symbol_base,
    symbol_quote,
)


def test_parse_source_all_representations() -> None:
    assert parse_source(Source.SOURCE_ALPACA) == BarSource.ALPACA
    assert parse_source(Source.SOURCE_BINANCE) == BarSource.BINANCE
    assert parse_source(Source.SOURCE_BYBIT) == BarSource.BYBIT
    assert parse_source(Source.SOURCE_OKX) == BarSource.OKX

    assert parse_source(1) == BarSource.ALPACA
    assert parse_source(5) == BarSource.BINANCE
    assert parse_source(6) == BarSource.BYBIT
    assert parse_source(7) == BarSource.OKX

    assert parse_source("1") == BarSource.ALPACA
    assert parse_source("5") == BarSource.BINANCE
    assert parse_source("6") == BarSource.BYBIT
    assert parse_source("7") == BarSource.OKX

    assert parse_source("SOURCE_BINANCE") == BarSource.BINANCE
    assert parse_source("binance") == BarSource.BINANCE
    assert parse_source(" OKX ") == BarSource.OKX

    # Non-hot-bar sources and venue IDs must drop cleanly
    for dropped in (
        None,
        True,
        0,
        "0",
        2,
        "2",
        Source.SOURCE_COINGECKO,
        "COINGECKO",
        3,
        "INTERNAL",
        4,
        "SENTIMENT",
        "alpaca_paper",
        "binance_testnet",
        "bybit_testnet",
        "okx_demo",
        "UNKNOWN",
    ):
        assert parse_source(dropped) is None


def test_source_to_venue_and_request_streams() -> None:
    assert source_to_venue(BarSource.ALPACA) == VenueId.ALPACA_PAPER
    assert source_to_venue(BarSource.BINANCE) == VenueId.BINANCE_TESTNET
    assert source_to_venue(BarSource.BYBIT) == VenueId.BYBIT_TESTNET
    assert source_to_venue(BarSource.OKX) == VenueId.OKX_DEMO

    assert request_stream(VenueId.ALPACA_PAPER) == "orders.requests.alpaca_paper"
    assert request_stream(VenueId.BINANCE_TESTNET) == "orders.requests.binance_testnet"
    assert request_stream(VenueId.BYBIT_TESTNET) == "orders.requests.bybit_testnet"
    assert request_stream(VenueId.OKX_DEMO) == "orders.requests.okx_demo"

    with pytest.raises(ValueError):
        request_stream("unknown_venue")


def test_universe_and_symbol_helpers() -> None:
    assert in_universe(VenueId.ALPACA_PAPER, "BTC/USD") is True
    assert in_universe(VenueId.ALPACA_PAPER, "BTC/USDT") is False
    assert in_universe(VenueId.BINANCE_TESTNET, "BTC/USDT") is True
    assert in_universe(VenueId.BINANCE_TESTNET, "BTC/USD") is False

    assert symbol_base("btc/usdt@kline_1m") == "BTC"
    assert symbol_quote("btc/usdt@kline_1m") == "USDT"
    assert symbol_base("ETH/USD") == "ETH"
    assert symbol_quote("ETH/USD") == "USD"
