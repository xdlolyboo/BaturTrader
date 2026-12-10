"""In-process canonical bar model decoded from `common.contracts.MarketDataEvent`."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from common.contracts import MarketDataEvent, Source
from pydantic import BaseModel, field_validator

from engine.domain.enums import BarSource


def canonical_timeframe(tf: str) -> str:
    """Normalize bar timeframe representations ('1m', '1min', '1Min') -> '1Min'."""
    key = tf.strip().lower().replace("min", "m")
    return {"1m": "1Min"}.get(key, tf.strip())


def normalize_timestamp_ms(raw_ts: int) -> int:
    """Normalize seconds epoch timestamps (< 1e12) into UTC milliseconds."""
    ts = int(raw_ts)
    if 0 < ts < 1_000_000_000_000:
        return ts * 1000
    return ts


_INT_SOURCE_MAP: dict[int, BarSource] = {
    int(Source.SOURCE_ALPACA): BarSource.ALPACA,
    int(Source.SOURCE_BINANCE): BarSource.BINANCE,
    int(Source.SOURCE_BYBIT): BarSource.BYBIT,
    int(Source.SOURCE_OKX): BarSource.OKX,
}


def _resolve_bar_source(raw: Any) -> BarSource | None:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return _INT_SOURCE_MAP.get(int(raw))
    token = str(raw or "").strip().upper().removeprefix("SOURCE_")
    try:
        return BarSource(token)
    except ValueError:
        return None


class CanonicalBar(BaseModel):
    """In-process decoded view of `common.contracts.MarketDataEvent`."""

    event_id: str
    symbol: str
    timestamp: int
    timeframe: str
    open: float
    high: float
    low: float
    close: float
    close_dec: Decimal
    volume: float
    source: str
    vwap: float | None = None
    exchange: str | None = None

    @field_validator("open", "high", "low", "close", "volume")
    @classmethod
    def _must_be_finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("Non-finite OHLCV float")
        return v

    @classmethod
    def from_wire(cls, ev: MarketDataEvent) -> CanonicalBar | None:
        """Convert wire `MarketDataEvent` to `CanonicalBar`, returning None if invalid or non-trading source."""
        src = _resolve_bar_source(ev.source)
        if src is None:
            return None

        tf = canonical_timeframe(ev.timeframe)
        close_d = Decimal(str(ev.close))
        open_f = float(ev.open)
        high_f = float(ev.high)
        low_f = float(ev.low)
        close_f = float(close_d)
        vol_f = float(ev.volume) if ev.volume is not None else 0.0

        if (
            not all(math.isfinite(x) for x in (open_f, high_f, low_f, close_f, vol_f))
            or high_f < low_f
            or close_f <= 0.0
            or vol_f < 0.0
        ):
            return None

        vwap_f: float | None = None
        if ev.vwap is not None and str(ev.vwap).strip() != "":
            val = float(ev.vwap)
            if math.isfinite(val) and val > 0.0:
                vwap_f = val

        ts_ms = normalize_timestamp_ms(ev.timestamp_ms)
        if ts_ms <= 0:
            return None

        return cls(
            event_id=str(ev.event_id),
            symbol=ev.symbol.strip().upper(),
            timestamp=ts_ms,
            timeframe=tf,
            open=open_f,
            high=high_f,
            low=low_f,
            close=close_f,
            close_dec=close_d,
            volume=vol_f,
            source=src.value,
            vwap=vwap_f,
            exchange=ev.exchange or None,
        )
