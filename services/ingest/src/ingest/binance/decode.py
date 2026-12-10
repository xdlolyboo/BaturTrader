"""Binance Spot Testnet WebSocket and REST kline/trade decoders."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from common.contracts import Source

from ingest.models import CanonicalBar, CanonicalTick, bar_event_id
from ingest.symbols import to_canonical


def _unwrap_stream_payload(msg: dict[str, Any]) -> dict[str, Any]:
    if "data" in msg and isinstance(msg["data"], dict):
        return msg["data"]
    return msg


def _build_kline_bar(
    k: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    symbol = to_canonical("BINANCE", str(k["s"]))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    ts_ms = int(k["t"])
    vol = Decimal(str(k["v"]))
    quote = Decimal(str(k["q"])) if k.get("q") is not None else None
    vwap = (quote / vol) if quote is not None and vol > 0 else None
    return CanonicalBar(
        event_id=bar_event_id(symbol, "1Min", ts_ms, "BINANCE"),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal(str(k["o"])),
        high=Decimal(str(k["h"])),
        low=Decimal(str(k["l"])),
        close=Decimal(str(k["c"])),
        volume=vol,
        vwap=vwap,
        exchange="binance",
        source=Source.SOURCE_BINANCE,
        sequence=0,
        n_trades=int(k["n"]) if k.get("n") is not None else None,
    )


def decode_closed_kline(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode a Binance kline WS frame ONLY when `x is True` and `i == '1m'`."""
    payload = _unwrap_stream_payload(msg)
    if payload.get("e") != "kline":
        return None
    k = payload.get("k") or {}
    if k.get("x") is not True:
        return None
    if k.get("i") != "1m":
        return None
    return _build_kline_bar(k, allowed_symbols=allowed_symbols)


def decode_unclosed_kline(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode an in-progress Binance kline (`x is False`) for in-memory preview only."""
    payload = _unwrap_stream_payload(msg)
    if payload.get("e") != "kline":
        return None
    k = payload.get("k") or {}
    if k.get("x") is not False or k.get("i") != "1m":
        return None
    return _build_kline_bar(k, allowed_symbols=allowed_symbols)


def decode_rest_kline(
    vendor_symbol: str,
    row: list[Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode a closed Binance `/api/v3/klines` REST array row."""
    symbol = to_canonical("BINANCE", vendor_symbol)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    ts_ms = int(row[0])
    vol = Decimal(str(row[5]))
    quote = Decimal(str(row[7])) if len(row) > 7 and row[7] is not None else None
    vwap = (quote / vol) if quote is not None and vol > 0 else None
    n_trades = int(row[8]) if len(row) > 8 and row[8] is not None else None
    return CanonicalBar(
        event_id=bar_event_id(symbol, "1Min", ts_ms, "BINANCE"),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal(str(row[1])),
        high=Decimal(str(row[2])),
        low=Decimal(str(row[3])),
        close=Decimal(str(row[4])),
        volume=vol,
        vwap=vwap,
        exchange="binance",
        source=Source.SOURCE_BINANCE,
        sequence=0,
        n_trades=n_trades,
    )


def decode_trade(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalTick | None:
    payload = _unwrap_stream_payload(msg)
    if payload.get("e") != "trade":
        return None
    symbol = to_canonical("BINANCE", str(payload["s"]))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    taker_side = "sell" if payload.get("m") else "buy"
    return CanonicalTick(
        symbol=symbol,
        timestamp_ms=int(payload["T"]),
        kind="trade",
        price=Decimal(str(payload["p"])),
        size=Decimal(str(payload["q"])),
        bid_price=None,
        bid_size=None,
        ask_price=None,
        ask_size=None,
        taker_side=taker_side,
        source=Source.SOURCE_BINANCE,
    )
