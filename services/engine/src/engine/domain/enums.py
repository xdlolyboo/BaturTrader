"""In-process domain enums for the BaturTrade decision engine."""

from __future__ import annotations

from enum import StrEnum


class VenueId(StrEnum):
    ALPACA_PAPER = "alpaca_paper"
    BINANCE_TESTNET = "binance_testnet"
    BYBIT_TESTNET = "bybit_testnet"
    OKX_DEMO = "okx_demo"


class BarSource(StrEnum):
    ALPACA = "ALPACA"
    BINANCE = "BINANCE"
    BYBIT = "BYBIT"
    OKX = "OKX"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class TimeInForce(StrEnum):
    GTC = "GTC"
    IOC = "IOC"
    DAY = "DAY"
    FOK = "FOK"


class SignalDirection(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"
    FLAT = "FLAT"
    HOLD = "HOLD"


class SuggestedAction(StrEnum):
    NEUTRAL = "NEUTRAL"
    BULLISH_IMPULSE = "BULLISH_IMPULSE"
    BEARISH_IMPULSE = "BEARISH_IMPULSE"
    IGNORE = "IGNORE"
