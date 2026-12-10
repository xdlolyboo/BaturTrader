"""Internal canonical data models and deterministic bar ID helpers for ingest."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from common.contracts import (
    SOURCE_WIRE_NAME,
    MarketDataEvent,
    Source,
    StreamEnvelope,
    make_bar_event_id,
)


def bar_event_id(
    symbol: str,
    timeframe: str,
    ts_ms: int,
    source: Source | str,
) -> str:
    """Return deterministic UUID v5 string via `common.contracts.make_bar_event_id`."""
    if timeframe != "1Min":
        raise ValueError(f"Unsupported ingest bar timeframe: {timeframe!r}")
    resolved_source = source if isinstance(source, Source) else Source.coerce(source, "SOURCE_")
    return make_bar_event_id(symbol, ts_ms, resolved_source)


@dataclass(frozen=True, slots=True)
class CanonicalBar:
    """Normalized closed 1Min bar produced by venue decoders and REST backfillers."""

    event_id: str
    symbol: str
    timestamp_ms: int
    timeframe: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    vwap: Decimal | None
    exchange: str
    source: Source
    sequence: int = 0
    n_trades: int | None = None

    @property
    def source_wire(self) -> str:
        return SOURCE_WIRE_NAME[self.source]

    def to_contract(self) -> MarketDataEvent:
        """Convert to the canonical `common.contracts.MarketDataEvent` wire model."""
        return MarketDataEvent(
            event_id=self.event_id,
            symbol=self.symbol,
            timestamp_ms=self.timestamp_ms,
            timeframe="1Min",
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            vwap=self.vwap,
            exchange=self.exchange,
            source=self.source,
            sequence=self.sequence,
        )

    def to_stream_fields(self) -> dict[str, str]:
        """Serialize as `common.contracts.StreamEnvelope` Redis Stream fields."""
        return StreamEnvelope.wrap(self.to_contract()).to_redis_fields()


@dataclass(frozen=True, slots=True)
class CanonicalTick:
    """Normalized warm-path trade or quote tick (in-process only, never on `market.bars`)."""

    symbol: str
    timestamp_ms: int
    kind: str  # "trade" | "quote"
    price: Decimal | None
    size: Decimal | None
    bid_price: Decimal | None
    bid_size: Decimal | None
    ask_price: Decimal | None
    ask_size: Decimal | None
    taker_side: str | None
    source: Source


@dataclass(frozen=True, slots=True)
class MacroSnapshot:
    """Off-bus CoinGecko macro snapshot stored in the in-memory TTL cache."""

    timestamp_ms: int
    symbol: str
    coingecko_id: str
    market_cap_rank: int | None
    market_cap_usd: Decimal | None
    volume_24h_usd: Decimal | None
    circulating_supply: Decimal | None
    btc_dominance_pct: Decimal | None
