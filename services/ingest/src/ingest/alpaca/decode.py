"""Alpaca crypto WebSocket and REST bar/tick decoders."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from common.contracts import Source

from ingest.models import CanonicalBar, CanonicalTick, bar_event_id
from ingest.symbols import to_canonical


def rfc3339_to_ms(ts: str) -> int:
    """Convert an RFC-3339 timestamp string into UTC epoch milliseconds."""
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1000)


def canonical_timeframe(vendor_tf: str | None = None) -> str:
    raw = (vendor_tf or "1Min").strip()
    folded = raw.replace("Min", "m").replace("MIN", "m").lower()
    if folded in ("1m", "1min") or raw == "1Min":
        return "1Min"
    raise ValueError(f"unsupported ingest timeframe: {vendor_tf!r}")


def _decode_bar_fields(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    raw_symbol = str(msg.get("S") or "")
    if not raw_symbol:
        return None
    symbol = to_canonical("ALPACA", raw_symbol)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    ts_ms = rfc3339_to_ms(str(msg["t"]))
    tf = canonical_timeframe(msg.get("timeframe") or "1Min")
    return CanonicalBar(
        event_id=bar_event_id(symbol, tf, ts_ms, "ALPACA"),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe=tf,
        open=Decimal(str(msg["o"])),
        high=Decimal(str(msg["h"])),
        low=Decimal(str(msg["l"])),
        close=Decimal(str(msg["c"])),
        volume=Decimal(str(msg["v"])),
        vwap=Decimal(str(msg["vw"])) if msg.get("vw") is not None else None,
        exchange=str(msg.get("x") or "alpaca"),
        source=Source.SOURCE_ALPACA,
        sequence=0,
        n_trades=int(msg["n"]) if msg.get("n") is not None else None,
    )


def decode_bar(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode an Alpaca closed 1Min bar (`T='b'` or REST row without `'T'`).

    In-progress bars (`T='u'`) and daily bars (`T='d'`) return `None`.
    """
    msg_type = msg.get("T")
    if msg_type is not None and msg_type != "b":
        return None
    return _decode_bar_fields(msg, allowed_symbols=allowed_symbols)


def decode_unclosed_bar(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode an in-progress Alpaca bar (`T='u'`) for in-memory preview only."""
    if msg.get("T") != "u":
        return None
    return _decode_bar_fields(msg, allowed_symbols=allowed_symbols)


def decode_trade(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalTick | None:
    if msg.get("T") != "t":
        return None
    symbol = to_canonical("ALPACA", str(msg["S"]))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    return CanonicalTick(
        symbol=symbol,
        timestamp_ms=rfc3339_to_ms(str(msg["t"])),
        kind="trade",
        price=Decimal(str(msg["p"])),
        size=Decimal(str(msg["s"])),
        bid_price=None,
        bid_size=None,
        ask_price=None,
        ask_size=None,
        taker_side=str(msg.get("tks")) if msg.get("tks") is not None else None,
        source=Source.SOURCE_ALPACA,
    )


def decode_quote(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalTick | None:
    if msg.get("T") != "q":
        return None
    symbol = to_canonical("ALPACA", str(msg["S"]))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    return CanonicalTick(
        symbol=symbol,
        timestamp_ms=rfc3339_to_ms(str(msg["t"])),
        kind="quote",
        price=None,
        size=None,
        bid_price=Decimal(str(msg["bp"])) if msg.get("bp") is not None else None,
        bid_size=Decimal(str(msg["bs"])) if msg.get("bs") is not None else None,
        ask_price=Decimal(str(msg["ap"])) if msg.get("ap") is not None else None,
        ask_size=Decimal(str(msg["as"])) if msg.get("as") is not None else None,
        taker_side=None,
        source=Source.SOURCE_ALPACA,
    )
