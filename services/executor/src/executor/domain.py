"""Core domain enums, dataclasses, exceptions, and client-order-id codecs."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

from common.paper_gate import PaperGateViolationError as CommonPaperGateViolationError


class Venue(StrEnum):
    """Supported paper/sandbox trading venues."""

    ALPACA_PAPER = "alpaca_paper"
    BINANCE_TESTNET = "binance_testnet"
    BYBIT_TESTNET = "bybit_testnet"
    OKX_DEMO = "okx_demo"

    @property
    def candle_source(self) -> str:
        """Map venue to canonical market_candles.source / common.contracts.Source name."""
        return {
            Venue.ALPACA_PAPER: "ALPACA",
            Venue.BINANCE_TESTNET: "BINANCE",
            Venue.BYBIT_TESTNET: "BYBIT",
            Venue.OKX_DEMO: "OKX",
        }[self]

    @property
    def quote_currency(self) -> Literal["USD", "USDT"]:
        return "USD" if self is Venue.ALPACA_PAPER else "USDT"

    @property
    def venue_short(self) -> Literal["alp", "bin", "byb", "okx"]:
        mapping: dict[Venue, Literal["alp", "bin", "byb", "okx"]] = {
            Venue.ALPACA_PAPER: "alp",
            Venue.BINANCE_TESTNET: "bin",
            Venue.BYBIT_TESTNET: "byb",
            Venue.OKX_DEMO: "okx",
        }
        return mapping[self]

    @property
    def default_local_admin_port(self) -> int:
        return {
            Venue.ALPACA_PAPER: 8081,
            Venue.BINANCE_TESTNET: 8082,
            Venue.BYBIT_TESTNET: 8083,
            Venue.OKX_DEMO: 8084,
        }[self]


VenueId = Venue


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class TimeInForce(StrEnum):
    DAY = "DAY"
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"


class OrderStatus(StrEnum):
    CREATED = "CREATED"
    SUBMITTING = "SUBMITTING"
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"

    @property
    def is_terminal(self) -> bool:
        return self in {
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
        }


class ActionKind(StrEnum):
    FILL = "FILL"
    PARTIAL_FILL = "PARTIAL_FILL"
    CANCEL = "CANCEL"
    REJECT = "REJECT"
    EXPIRE = "EXPIRE"


def loads_decimal(raw: str | bytes) -> Any:
    """Parse JSON converting all floating-point literals directly to Decimal."""
    return json.loads(raw, parse_float=Decimal)


def normalize_symbol(raw: str) -> str:
    """Normalize vendor symbols ('BTCUSDT', 'BTC-USDT', 'BTC/USD') to 'BASE/QUOTE'."""
    s = raw.strip().upper()
    if "/" in s:
        return s
    if "-" in s:
        return s.replace("-", "/")
    for quote in ("USDT", "USDC", "USD", "BTC", "ETH"):
        if s.endswith(quote) and len(s) > len(quote):
            return f"{s[:-len(quote)]}/{quote}"
    return s


def build_flatten_client_order_id(symbol: str, event_id: str, venue: Venue | str) -> str:
    """Build canonical flatten client_order_id: kill_{slug}_{8hex}_{venue_short}."""
    resolved_venue = venue if isinstance(venue, Venue) else Venue(venue)
    slug = symbol.strip().lower().replace("/", "").replace("-", "")
    hex8 = re.sub(r"[^0-9a-fA-F]", "", event_id).lower()[:8]
    if len(hex8) < 8:
        hex8 = hex8.ljust(8, "0")
    return f"kill_{slug}_{hex8}_{resolved_venue.venue_short}"


@runtime_checkable
class ClientIDCodec(Protocol):
    """Protocol mapping canonical OMS client_order_id <-> venue wire format."""

    def to_venue(self, client_order_id: str) -> str: ...
    def from_venue(self, wire_id: str) -> str: ...
    def register_mapping(self, client_order_id: str, wire_id: str) -> None: ...


class PassthroughClientIDCodec:
    """Client-order-id codec for Alpaca, Binance, and Bybit (up to 36 chars)."""

    def __init__(self) -> None:
        self._wire_to_canon: dict[str, str] = {}

    def to_venue(self, client_order_id: str) -> str:
        if not client_order_id or len(client_order_id) > 36:
            raise ValueError(f"client_order_id {client_order_id!r} invalid (1..36 chars)")
        return client_order_id

    def from_venue(self, wire_id: str) -> str:
        return self._wire_to_canon.get(wire_id, wire_id)

    def register_mapping(self, client_order_id: str, wire_id: str) -> None:
        self._wire_to_canon[wire_id] = client_order_id


class OkxClientIDCodec:
    """Lossless 32-char alphanumeric clOrdId codec for OKX Demo V5."""

    _HEX32_RE = re.compile(r"^[0-9a-fA-F]{32}$")
    _KILL_WIRE_RE = re.compile(r"^kill([a-z0-9]+)([0-9a-f]{8})(alp|bin|byb|okx)$")

    def __init__(self) -> None:
        self._wire_to_canon: dict[str, str] = {}

    def to_venue(self, client_order_id: str) -> str:
        try:
            u = UUID(client_order_id)
            wire = u.hex
            self._wire_to_canon[wire] = client_order_id
            return wire
        except ValueError:
            pass
        wire = re.sub(r"[^a-zA-Z0-9]", "", client_order_id)
        if not wire or len(wire) > 32:
            raise ValueError(
                f"OKX clOrdId {wire!r} from {client_order_id!r} invalid (1..32 alphanumeric)"
            )
        self._wire_to_canon[wire] = client_order_id
        return wire

    def from_venue(self, wire_id: str) -> str:
        if wire_id in self._wire_to_canon:
            return self._wire_to_canon[wire_id]
        if self._HEX32_RE.match(wire_id):
            s = wire_id.lower()
            return f"{s[:8]}-{s[8:12]}-{s[12:16]}-{s[16:20]}-{s[20:32]}"
        m = self._KILL_WIRE_RE.match(wire_id.lower())
        if m:
            slug, hex8, vshort = m.groups()
            return f"kill_{slug}_{hex8}_{vshort}"
        return wire_id

    def register_mapping(self, client_order_id: str, wire_id: str) -> None:
        self._wire_to_canon[wire_id] = client_order_id


class ClientIDCodecs:
    """Factory/namespace for venue client_order_id codecs and flatten ID builders."""

    Passthrough = PassthroughClientIDCodec
    Okx = OkxClientIDCodec

    @staticmethod
    def for_venue(venue: Venue | str) -> ClientIDCodec:
        resolved = venue if isinstance(venue, Venue) else Venue(venue)
        if resolved is Venue.OKX_DEMO:
            return OkxClientIDCodec()
        return PassthroughClientIDCodec()

    @staticmethod
    def build_flatten_id(symbol: str, event_id: str, venue: Venue | str) -> str:
        return build_flatten_client_order_id(symbol, event_id, venue)


@dataclass(slots=True, frozen=True)
class RiskParameters:
    max_notional: Decimal | None = None
    max_deviation_bps: int | None = None
    reduce_only: bool = False
    kill_switch_exempt: bool = False
    strategy_name: str = ""


@dataclass(slots=True)
class OrderRequest:
    event_id: str
    client_order_id: str
    signal_id: str | None
    venue: Venue
    symbol: str
    side: Side
    order_type: OrderType
    quantity: Decimal | None
    notional: Decimal | None
    limit_price: Decimal | None
    time_in_force: TimeInForce
    risk: RiskParameters
    intent_at: datetime
    submitted_at: datetime | None = None

    def has_valid_qty_xor_notional(self) -> bool:
        has_qty = self.quantity is not None and self.quantity > Decimal(0)
        has_notional = self.notional is not None and self.notional > Decimal(0)
        return has_qty != has_notional


@dataclass(slots=True, frozen=True)
class OrderResponse:
    client_order_id: str
    venue_client_id: str
    broker_order_id: str
    status: OrderStatus
    accepted_at: datetime
    effective_tif: TimeInForce
    quantized_qty: Decimal | None = None
    quantized_price: Decimal | None = None
    message: str = ""


@dataclass(slots=True)
class OrderState:
    order_id: str
    client_order_id: str
    venue_client_id: str
    broker_order_id: str | None
    signal_id: str | None
    venue: Venue
    symbol: str
    side: Side
    order_type: OrderType
    time_in_force: TimeInForce
    status: OrderStatus
    ordered_qty: Decimal | None
    ordered_notional: Decimal | None
    filled_qty: Decimal = Decimal(0)
    remaining_qty: Decimal = Decimal(0)
    avg_fill_price: Decimal = Decimal(0)
    limit_price: Decimal | None = None
    reject_reason: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True, frozen=True)
class AccountSummary:
    venue: Venue
    quote_currency: str
    equity: Decimal
    cash: Decimal
    buying_power: Decimal
    non_marginable_buying_power: Decimal
    unrealized_pnl: Decimal
    realized_pnl_today: Decimal
    realized_pnl_week: Decimal
    pattern_day_trader: bool = False
    trading_blocked: bool = False
    as_of: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True, frozen=True)
class Position:
    venue: Venue
    symbol: str
    qty: Decimal
    avg_entry_price: Decimal
    market_price: Decimal
    market_value: Decimal
    unrealized_pnl: Decimal
    side: Side = Side.BUY


@dataclass(slots=True, frozen=True)
class AssetBalance:
    asset: str
    available: Decimal
    locked: Decimal

    @property
    def total(self) -> Decimal:
        return self.available + self.locked


@dataclass(slots=True, frozen=True)
class ActionRecord:
    venue: Venue
    timestamp: datetime
    kind: ActionKind
    symbol: str
    side: Side
    qty: Decimal
    price: Decimal
    fee: Decimal
    exec_id: str | None
    client_order_id: str
    broker_order_id: str | None
    status: OrderStatus
    reason: str | None = None


@dataclass(slots=True, frozen=True)
class ExecutionReport:
    event_id: str
    exec_id: str
    client_order_id: str
    broker_order_id: str
    venue: Venue
    symbol: str
    side: Side
    status: OrderStatus
    event: Literal["new", "partial_fill", "fill", "canceled", "expired", "rejected"]
    last_qty: Decimal
    last_price: Decimal
    filled_qty: Decimal
    remaining_qty: Decimal
    avg_fill_price: Decimal
    fee: Decimal
    timestamp: datetime
    reason: str = ""


class ExecutorError(Exception):
    """Base exception for all executor errors."""


class IdempotentReplayError(ExecutorError):
    """Raised when a duplicate client_order_id intent is received."""

    def __init__(self, client_order_id: str, existing_status: OrderStatus) -> None:
        super().__init__(
            f"Duplicate client_order_id={client_order_id} (status={existing_status})"
        )
        self.client_order_id = client_order_id
        self.existing_status = existing_status


class IllegalTransitionError(ExecutorError):
    """Raised on an invalid OMS order state transition."""


class RiskRejectedError(ExecutorError):
    """Raised when pre-trade risk or venue validation rejects an order."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class SubmitInDoubtError(ExecutorError):
    """Raised on HTTP timeout, 5xx, or lease loss mid-submit where order may exist remotely."""


class DuplicateClientOrderError(ExecutorError):
    """Raised when the venue rejects a submit as a duplicate client_order_id."""


class BrokerUnavailableError(ExecutorError):
    """Raised when adapter is disconnected or catching up."""


class DriftUnrecoverableError(ExecutorError):
    """Raised when local vs remote state drift violates terminal state invariants."""


class PaperGateViolationError(CommonPaperGateViolationError, ExecutorError):
    """Raised when TRADING_MODE != paper, live factory requested, or host/header check fails."""
