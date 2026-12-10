"""OKX Demo WebSocket and REST candle1m/trades decoders."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from common.contracts import Source

from ingest.models import CanonicalBar, CanonicalTick, bar_event_id
from ingest.symbols import to_canonical


def _build_okx_bar(symbol: str, row: list[Any]) -> CanonicalBar:
    ts_ms = int(row[0])
    vol = Decimal(str(row[5]))
    quote = Decimal(str(row[7])) if len(row) > 7 and row[7] not in (None, "") else None
    vwap = (quote / vol) if quote is not None and vol > 0 else None
    return CanonicalBar(
        event_id=bar_event_id(symbol, "1Min", ts_ms, "OKX"),
        symbol=symbol,
        timestamp_ms=ts_ms,
        timeframe="1Min",
        open=Decimal(str(row[1])),
        high=Decimal(str(row[2])),
        low=Decimal(str(row[3])),
        close=Decimal(str(row[4])),
        volume=vol,
        vwap=vwap,
        exchange="okx",
        source=Source.SOURCE_OKX,
        sequence=0,
    )


def decode_confirmed_candles(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> list[CanonicalBar]:
    """Decode OKX `candle1m` frames ONLY when `confirm == '1'` (`row[8] == '1'`)."""
    arg = msg.get("arg") or {}
    if arg.get("channel") != "candle1m":
        return []
    inst = arg.get("instId")
    if not inst:
        return []
    symbol = to_canonical("OKX", str(inst))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return []

    out: list[CanonicalBar] = []
    for row in msg.get("data") or []:
        if len(row) < 9 or str(row[8]) != "1":
            continue
        out.append(_build_okx_bar(symbol, row))
    return out


def decode_unconfirmed_candles(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> list[CanonicalBar]:
    """Decode in-progress OKX `candle1m` rows (`confirm == '0'`)."""
    arg = msg.get("arg") or {}
    if arg.get("channel") != "candle1m":
        return []
    inst = arg.get("instId")
    if not inst:
        return []
    symbol = to_canonical("OKX", str(inst))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return []

    out: list[CanonicalBar] = []
    for row in msg.get("data") or []:
        if len(row) < 9 or str(row[8]) != "0":
            continue
        out.append(_build_okx_bar(symbol, row))
    return out


def decode_rest_candle(
    inst_id: str,
    row: list[Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> CanonicalBar | None:
    """Decode a confirmed OKX REST candle row."""
    if len(row) < 9 or str(row[8]) != "1":
        return None
    symbol = to_canonical("OKX", inst_id)
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return None
    return _build_okx_bar(symbol, row)


def decode_trades(
    msg: dict[str, Any],
    *,
    allowed_symbols: set[str] | None = None,
) -> list[CanonicalTick]:
    arg = msg.get("arg") or {}
    if arg.get("channel") != "trades":
        return []
    inst = arg.get("instId")
    if not inst:
        return []
    symbol = to_canonical("OKX", str(inst))
    if allowed_symbols is not None and symbol not in allowed_symbols:
        return []

    ticks: list[CanonicalTick] = []
    for row in msg.get("data") or []:
        side_raw = str(row.get("side") or "").lower()
        ticks.append(
            CanonicalTick(
                symbol=symbol,
                timestamp_ms=int(row["ts"]),
                kind="trade",
                price=Decimal(str(row["px"])),
                size=Decimal(str(row["sz"])),
                bid_price=None,
                bid_size=None,
                ask_price=None,
                ask_size=None,
                taker_side=side_raw if side_raw in {"buy", "sell"} else None,
                source=Source.SOURCE_OKX,
            )
        )
    return ticks
