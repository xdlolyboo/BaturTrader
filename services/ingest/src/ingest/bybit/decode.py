"""Bybit V5 Testnet Spot WebSocket and REST kline/trade decoders."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from common.contracts import Source

from ingest.models import CanonicalBar, CanonicalTick, bar_event_id
from ingest.symbols import to_canonical


def _build_bybit_bar(
    symbol: str,
    row: dict[str, Any],
) -> CanonicalBar:
    ts_ms = int(row["start"])
    vol = Decimal(str(row["volume"]))
    turnover = Decimal(str(row["turnover"])) if row.get("turnover") is not None else None
    vwap = (turnover / vol) if turnover is not None and vol > 0 else None
    return CanonicalBar(
        event_id=bar_event_id(symbol, "1Min", ts_ms, "BYBIT"),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal(str(row["open"])),
        high=Decimal(str(row["high"])),
        low=Decimal(str(row["low"])),
        close=Decimal(str(row["close"])),
        volume=vol,
        vwap=vwap,
        exchange="bybit",
        source=Source.SOURCE_BYBIT,
        sequence=0,
    )


def decode_confirmed_klines(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> list[CanonicalBar]:
    """Decode Bybit V5 `kline.1.{symbol}` rows ONLY when `confirm is True`."""
    topic = str(msg.get("topic") or "")
    if not topic.startswith("kline.1."):
        return []
    vendor = topic.rsplit(".", 1)[-1]
    symbol = to_canonical("BYBIT", vendor)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return []

    out: list[CanonicalBar] = []
    for row in msg.get("data") or []:
        if row.get("confirm") is not True:
            continue
        if str(row.get("interval")) != "1":
            continue
        out.append(_build_bybit_bar(symbol, row))
    return out


def decode_unconfirmed_klines(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> list[CanonicalBar]:
    """Decode in-progress Bybit `kline.1.{symbol}` rows (`confirm is False`)."""
    topic = str(msg.get("topic") or "")
    if not topic.startswith("kline.1."):
        return []
    vendor = topic.rsplit(".", 1)[-1]
    symbol = to_canonical("BYBIT", vendor)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return []

    out: list[CanonicalBar] = []
    for row in msg.get("data") or []:
        if row.get("confirm") is not False or str(row.get("interval")) != "1":
            continue
        out.append(_build_bybit_bar(symbol, row))
    return out


def decode_rest_kline(
    vendor_symbol: str,
    row: list[str],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode a Bybit `/v5/market/kline` row `[startTime, open, high, low, close, vol, turnover]`."""
    symbol = to_canonical("BYBIT", vendor_symbol)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    ts_ms = int(row[0])
    vol = Decimal(str(row[5]))
    turnover = Decimal(str(row[6])) if len(row) > 6 and row[6] not in (None, "") else None
    vwap = (turnover / vol) if turnover is not None and vol > 0 else None
    return CanonicalBar(
        event_id=bar_event_id(symbol, "1Min", ts_ms, "BYBIT"),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal(str(row[1])),
        high=Decimal(str(row[2])),
        low=Decimal(str(row[3])),
        close=Decimal(str(row[4])),
        volume=vol,
        vwap=vwap,
        exchange="bybit",
        source=Source.SOURCE_BYBIT,
        sequence=0,
    )


def decode_trades(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> list[CanonicalTick]:
    topic = str(msg.get("topic") or "")
    if not topic.startswith("publicTrade."):
        return []
    vendor = topic.rsplit(".", 1)[-1]
    symbol = to_canonical("BYBIT", vendor)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return []

    ticks: list[CanonicalTick] = []
    for row in msg.get("data") or []:
        side_raw = str(row.get("S") or "").lower()
        ticks.append(
            CanonicalTick(
                symbol=symbol,
                timestamp_ms=int(row["T"]),
                kind="trade",
                price=Decimal(str(row["p"])),
                size=Decimal(str(row["v"])),
                bid_price=None,
                bid_size=None,
                ask_price=None,
                ask_size=None,
                taker_side=side_raw if side_raw in {"buy", "sell"} else None,
                source=Source.SOURCE_BYBIT,
            )
        )
    return ticks
