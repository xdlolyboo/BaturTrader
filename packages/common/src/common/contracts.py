"""Canonical IPC contracts for BaturTrade (packages/common/src/common/contracts.py).

Replaces protobuf codegen in the Python-only stack while preserving 1:1 message names,
field names, enum names, and enum integer values from the historical proto specification.
"""

from __future__ import annotations

import json
import re
import uuid
from decimal import Decimal, InvalidOperation
from enum import IntEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)

SCHEMA_PACKAGE = "baturtrade.v1"
SCHEMA_VERSION = "1"
CONTENT_TYPE_JSON = "application/json"

# Deterministic UUID v5 namespaces
BAR_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
ORDER_NAMESPACE = uuid.UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")

Venue = Literal["alpaca_paper", "binance_testnet", "bybit_testnet", "okx_demo"]
VALID_VENUES: frozenset[str] = frozenset(
    {"alpaca_paper", "binance_testnet", "bybit_testnet", "okx_demo"}
)

VenueShort = Literal["alp", "bin", "byb", "okx"]
VENUE_SHORT_MAP: dict[str, VenueShort] = {
    "alpaca_paper": "alp",
    "binance_testnet": "bin",
    "bybit_testnet": "byb",
    "okx_demo": "okx",
}

CANONICAL_SYMBOL_RE = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+$")
FLATTEN_CLIENT_ORDER_ID_RE = re.compile(
    r"^kill_[a-z0-9_]+_[0-9a-f]{8}_(alp|bin|byb|okx)$"
)


def _serialize_decimal(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value.normalize(), "f") if value != Decimal(0) else "0"


def _parse_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Decimal value must be finite")
        return value
    if isinstance(value, float):
        raise TypeError("Floats are forbidden for monetary/quantity fields; use Decimal or str")
    if isinstance(value, (int, str)):
        text = str(value).strip()
        if not text:
            raise ValueError("Empty decimal string")
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal value: {value!r}") from exc
        if not dec.is_finite():
            raise ValueError("Decimal value must be finite")
        return dec
    raise TypeError(f"Unsupported type for Decimal: {type(value).__name__}")


def _parse_optional_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    return _parse_decimal(value)


DecimalStr = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json"),
]
OptionalDecimalStr = Annotated[
    Decimal | None,
    PlainSerializer(
        lambda v: "" if v is None else format(v, "f"),
        return_type=str,
        when_used="json",
    ),
]


class _ProtoCompatibleIntEnum(IntEnum):
    """IntEnum that accepts int, numeric str ('5'), full proto name ('SOURCE_BINANCE'),
    or short suffix ('BINANCE') during validation.
    """

    @classmethod
    def coerce(cls, value: Any, prefix: str) -> Self:
        if isinstance(value, cls):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            return cls(value)
        if isinstance(value, str):
            token = value.strip().upper()
            if token.isdigit():
                return cls(int(token))
            if token in cls.__members__:
                return cls.__members__[token]
            prefixed = f"{prefix}{token}"
            if prefixed in cls.__members__:
                return cls.__members__[prefixed]
        raise ValueError(f"Invalid {cls.__name__} value: {value!r}")


class Source(_ProtoCompatibleIntEnum):
    SOURCE_UNSPECIFIED = 0
    SOURCE_ALPACA = 1
    SOURCE_COINGECKO = 2
    SOURCE_INTERNAL = 3
    SOURCE_SENTIMENT = 4
    SOURCE_BINANCE = 5
    SOURCE_BYBIT = 6
    SOURCE_OKX = 7

    # Short aliases
    UNSPECIFIED = 0
    ALPACA = 1
    COINGECKO = 2
    INTERNAL = 3
    SENTIMENT = 4
    BINANCE = 5
    BYBIT = 6
    OKX = 7

    @property
    def short_name(self) -> str:
        return self.name.removeprefix("SOURCE_")


SOURCE_WIRE_NAME: dict[Source, str] = {
    Source.SOURCE_UNSPECIFIED: "UNSPECIFIED",
    Source.SOURCE_ALPACA: "ALPACA",
    Source.SOURCE_COINGECKO: "COINGECKO",
    Source.SOURCE_INTERNAL: "INTERNAL",
    Source.SOURCE_SENTIMENT: "SENTIMENT",
    Source.SOURCE_BINANCE: "BINANCE",
    Source.SOURCE_BYBIT: "BYBIT",
    Source.SOURCE_OKX: "OKX",
}

HOT_BAR_SOURCES: frozenset[Source] = frozenset(
    {
        Source.SOURCE_ALPACA,
        Source.SOURCE_BINANCE,
        Source.SOURCE_BYBIT,
        Source.SOURCE_OKX,
    }
)

SOURCE_TO_VENUE_MAP: dict[Source, Venue] = {
    Source.SOURCE_ALPACA: "alpaca_paper",
    Source.SOURCE_BINANCE: "binance_testnet",
    Source.SOURCE_BYBIT: "bybit_testnet",
    Source.SOURCE_OKX: "okx_demo",
}

VENUE_TO_SOURCE_MAP: dict[str, Source] = {v: k for k, v in SOURCE_TO_VENUE_MAP.items()}


class Side(_ProtoCompatibleIntEnum):
    SIDE_UNSPECIFIED = 0
    SIDE_BUY = 1
    SIDE_SELL = 2

    # Short aliases
    UNSPECIFIED = 0
    BUY = 1
    SELL = 2


class OrderType(_ProtoCompatibleIntEnum):
    ORDER_TYPE_UNSPECIFIED = 0
    ORDER_TYPE_MARKET = 1
    ORDER_TYPE_LIMIT = 2

    # Short aliases
    UNSPECIFIED = 0
    MARKET = 1
    LIMIT = 2


class TimeInForce(_ProtoCompatibleIntEnum):
    TIME_IN_FORCE_UNSPECIFIED = 0
    TIME_IN_FORCE_DAY = 1
    TIME_IN_FORCE_GTC = 2
    TIME_IN_FORCE_IOC = 3
    TIME_IN_FORCE_FOK = 4

    # Short aliases
    UNSPECIFIED = 0
    DAY = 1
    GTC = 2
    IOC = 3
    FOK = 4


class SignalDirection(_ProtoCompatibleIntEnum):
    SIGNAL_DIRECTION_UNSPECIFIED = 0
    SIGNAL_DIRECTION_LONG = 1
    SIGNAL_DIRECTION_SHORT = 2
    SIGNAL_DIRECTION_FLAT = 3
    SIGNAL_DIRECTION_HOLD = 4

    # Short aliases
    UNSPECIFIED = 0
    LONG = 1
    SHORT = 2
    FLAT = 3
    HOLD = 4


class OrderStatus(_ProtoCompatibleIntEnum):
    ORDER_STATUS_UNSPECIFIED = 0
    ORDER_STATUS_CREATED = 1
    ORDER_STATUS_SUBMITTING = 2
    ORDER_STATUS_NEW = 3
    ORDER_STATUS_PARTIALLY_FILLED = 4
    ORDER_STATUS_FILLED = 5
    ORDER_STATUS_CANCELED = 6
    ORDER_STATUS_REJECTED = 7
    ORDER_STATUS_EXPIRED = 8

    # Short aliases
    UNSPECIFIED = 0
    CREATED = 1
    SUBMITTING = 2
    NEW = 3
    PARTIALLY_FILLED = 4
    FILLED = 5
    CANCELED = 6
    REJECTED = 7
    EXPIRED = 8


class SuggestedAction(_ProtoCompatibleIntEnum):
    SUGGESTED_ACTION_UNSPECIFIED = 0
    SUGGESTED_ACTION_NONE = 1
    SUGGESTED_ACTION_BULLISH_IMPULSE = 2
    SUGGESTED_ACTION_BEARISH_IMPULSE = 3
    SUGGESTED_ACTION_ATTENUATE = 4

    # Short aliases
    UNSPECIFIED = 0
    NONE = 1
    BULLISH_IMPULSE = 2
    BEARISH_IMPULSE = 3
    ATTENUATE = 4


class NotificationSeverity(_ProtoCompatibleIntEnum):
    NOTIFICATION_SEVERITY_UNSPECIFIED = 0
    NOTIFICATION_SEVERITY_INFO = 1
    NOTIFICATION_SEVERITY_WARN = 2
    NOTIFICATION_SEVERITY_CRITICAL = 3

    # Short aliases
    UNSPECIFIED = 0
    INFO = 1
    WARN = 2
    CRITICAL = 3


class NotificationKind(_ProtoCompatibleIntEnum):
    NOTIFICATION_KIND_UNSPECIFIED = 0
    NOTIFICATION_KIND_FILL = 1
    NOTIFICATION_KIND_RISK_BREACH = 2
    NOTIFICATION_KIND_DAILY_PNL = 3
    NOTIFICATION_KIND_COMMAND_ACK = 4
    NOTIFICATION_KIND_SYSTEM = 5
    NOTIFICATION_KIND_SENTIMENT = 6

    # Short aliases
    UNSPECIFIED = 0
    FILL = 1
    RISK_BREACH = 2
    DAILY_PNL = 3
    COMMAND_ACK = 4
    SYSTEM = 5
    SENTIMENT = 6


class EmergencyCommand(_ProtoCompatibleIntEnum):
    EMERGENCY_COMMAND_UNSPECIFIED = 0
    EMERGENCY_COMMAND_KILL = 1
    EMERGENCY_COMMAND_PAUSE = 2
    EMERGENCY_COMMAND_RESUME = 3

    # Short aliases
    UNSPECIFIED = 0
    KILL = 1
    PAUSE = 2
    RESUME = 3


class CommandTarget(_ProtoCompatibleIntEnum):
    COMMAND_TARGET_UNSPECIFIED = 0
    COMMAND_TARGET_EXECUTOR = 1
    COMMAND_TARGET_ENGINE = 2
    COMMAND_TARGET_BOTH = 3

    # Short aliases
    UNSPECIFIED = 0
    EXECUTOR = 1
    ENGINE = 2
    BOTH = 3


EmergencyTarget = CommandTarget


def make_bar_event_id(symbol: str, timestamp_ms: int, source: Source) -> str:
    """Deterministic UUID v5 for a canonical 1Min bar: symbol|1Min|ts|{SOURCE}."""
    seed = f"{symbol}|1Min|{timestamp_ms}|{source.short_name}"
    return str(uuid.uuid5(BAR_NAMESPACE, seed))


def make_flatten_client_order_id(symbol: str, event_id: str, venue: str) -> str:
    """Locked §5.6 flatten client_order_id: kill_{slug}_{8hex}_{venue_short}."""
    if venue not in VENUE_SHORT_MAP:
        raise ValueError(f"Unknown venue for flatten client_order_id: {venue!r}")
    slug = symbol.strip().lower().replace("/", "_").replace("-", "_")
    hex8 = event_id.strip().replace("-", "").lower()[:8]
    if len(hex8) != 8 or not all(c in "0123456789abcdef" for c in hex8):
        raise ValueError(f"event_id must start with at least 8 hex chars: {event_id!r}")
    venue_short = VENUE_SHORT_MAP[venue]
    return f"kill_{slug}_{hex8}_{venue_short}"


class _ContractBase(BaseModel):
    """Base class for all BaturTrade bus contracts.

    Producers validate strictly; consumers use `from_json_wire` which ignores unknown
    additive fields for rolling-deploy forward compatibility.
    """

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    @classmethod
    def from_json_wire(cls, raw_json: str | bytes) -> Self:
        return cls.model_validate_json(raw_json)


class MarketDataEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    symbol: str
    timestamp_ms: int = Field(gt=0)
    timeframe: Literal["1Min"] = "1Min"
    open: DecimalStr
    high: DecimalStr
    low: DecimalStr
    close: DecimalStr
    volume: DecimalStr
    vwap: OptionalDecimalStr = None
    exchange: str = ""
    source: Source
    sequence: int = Field(default=0, ge=0)

    @field_validator("event_id")
    @classmethod
    def _check_uuid(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("symbol")
    @classmethod
    def _check_symbol(cls, v: str) -> str:
        if not CANONICAL_SYMBOL_RE.match(v):
            raise ValueError(f"Non-canonical symbol: {v!r}")
        return v

    @field_validator("open", "high", "low", "close", "volume", mode="before")
    @classmethod
    def _check_dec(cls, v: Any) -> Decimal:
        return _parse_decimal(v)

    @field_validator("vwap", mode="before")
    @classmethod
    def _check_opt_dec(cls, v: Any) -> Decimal | None:
        return _parse_optional_decimal(v)

    @field_validator("source", mode="before")
    @classmethod
    def _check_source(cls, v: Any) -> Source:
        src = Source.coerce(v, "SOURCE_")
        if src not in HOT_BAR_SOURCES:
            raise ValueError(f"MarketDataEvent.source must be a venue bar source, got {src.name}")
        return src


class TradeSignalEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    strategy_name: str = Field(min_length=1)
    symbol: str
    timestamp_ms: int = Field(gt=0)
    direction: SignalDirection
    confidence: float = Field(ge=0.0, le=1.0)
    bar_event_id: str = ""
    metadata_json: str = "{}"
    venue: Venue

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("bar_event_id")
    @classmethod
    def _check_bar_event_id(cls, v: str) -> str:
        if v:
            uuid.UUID(v)
        return v

    @field_validator("symbol")
    @classmethod
    def _check_symbol(cls, v: str) -> str:
        if not CANONICAL_SYMBOL_RE.match(v):
            raise ValueError(f"Non-canonical symbol: {v!r}")
        return v

    @field_validator("direction", mode="before")
    @classmethod
    def _check_direction(cls, v: Any) -> SignalDirection:
        return SignalDirection.coerce(v, "SIGNAL_DIRECTION_")


class RiskParameters(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    max_notional: DecimalStr
    max_deviation_bps: int = Field(gt=0)
    reduce_only: bool = False
    kill_switch_exempt: bool = False

    @field_validator("max_notional", mode="before")
    @classmethod
    def _check_max_notional(cls, v: Any) -> Decimal:
        dec = _parse_decimal(v)
        if dec <= 0:
            raise ValueError("max_notional must be > 0")
        return dec


class OrderRequestEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    client_order_id: str
    signal_id: str = ""
    symbol: str
    action: Side
    order_type: OrderType
    quantity: OptionalDecimalStr = None
    notional: OptionalDecimalStr = None
    limit_price: OptionalDecimalStr = None
    time_in_force: TimeInForce = TimeInForce.TIME_IN_FORCE_GTC
    timestamp_ms: int = Field(gt=0)
    risk_parameters: RiskParameters
    venue: Venue

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("client_order_id")
    @classmethod
    def _check_client_order_id(cls, v: str) -> str:
        if FLATTEN_CLIENT_ORDER_ID_RE.match(v):
            return v
        try:
            uuid.UUID(v)
        except ValueError as exc:
            raise ValueError(
                f"client_order_id must be a UUID or locked flatten id "
                f"'kill_{{slug}}_{{8hex}}_{{alp|bin|byb|okx}}', got {v!r}"
            ) from exc
        return v

    @field_validator("symbol")
    @classmethod
    def _check_symbol(cls, v: str) -> str:
        if not CANONICAL_SYMBOL_RE.match(v):
            raise ValueError(f"Non-canonical symbol: {v!r}")
        return v

    @field_validator("action", mode="before")
    @classmethod
    def _check_side(cls, v: Any) -> Side:
        side = Side.coerce(v, "SIDE_")
        if side == Side.SIDE_UNSPECIFIED:
            raise ValueError("action must be SIDE_BUY or SIDE_SELL")
        return side

    @field_validator("order_type", mode="before")
    @classmethod
    def _check_order_type(cls, v: Any) -> OrderType:
        ot = OrderType.coerce(v, "ORDER_TYPE_")
        if ot == OrderType.ORDER_TYPE_UNSPECIFIED:
            raise ValueError("order_type must be MARKET or LIMIT")
        return ot

    @field_validator("time_in_force", mode="before")
    @classmethod
    def _check_tif(cls, v: Any) -> TimeInForce:
        return TimeInForce.coerce(v, "TIME_IN_FORCE_")

    @field_validator("quantity", "notional", "limit_price", mode="before")
    @classmethod
    def _check_opt_dec(cls, v: Any) -> Decimal | None:
        return _parse_optional_decimal(v)

    @model_validator(mode="after")
    def _check_qty_or_notional(self) -> Self:
        has_qty = self.quantity is not None and self.quantity > 0
        has_notional = self.notional is not None and self.notional > 0
        if has_qty == has_notional:
            raise ValueError("Exactly one of quantity or notional must be set and > 0")
        if self.order_type == OrderType.ORDER_TYPE_LIMIT and (
            self.limit_price is None or self.limit_price <= 0
        ):
            raise ValueError("limit_price > 0 is required for LIMIT orders")
        return self


class ExecutionReportEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    client_order_id: str = Field(min_length=1)
    broker_order_id: str = ""
    exec_id: str = ""
    symbol: str
    status: OrderStatus
    filled_qty: DecimalStr
    remaining_qty: DecimalStr
    avg_fill_price: OptionalDecimalStr = None
    last_fill_price: OptionalDecimalStr = None
    last_fill_qty: OptionalDecimalStr = None
    fee: OptionalDecimalStr = None
    reject_reason: str = ""
    timestamp_ms: int = Field(gt=0)
    venue: Venue

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("symbol")
    @classmethod
    def _check_symbol(cls, v: str) -> str:
        if not CANONICAL_SYMBOL_RE.match(v):
            raise ValueError(f"Non-canonical symbol: {v!r}")
        return v

    @field_validator("status", mode="before")
    @classmethod
    def _check_status(cls, v: Any) -> OrderStatus:
        return OrderStatus.coerce(v, "ORDER_STATUS_")

    @field_validator("filled_qty", "remaining_qty", mode="before")
    @classmethod
    def _check_dec(cls, v: Any) -> Decimal:
        return _parse_decimal(v)

    @field_validator("avg_fill_price", "last_fill_price", "last_fill_qty", "fee", mode="before")
    @classmethod
    def _check_opt_dec(cls, v: Any) -> Decimal | None:
        return _parse_optional_decimal(v)


class SentimentScoreEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    source_id: str = Field(min_length=1)
    symbol: str
    timestamp_ms: int = Field(gt=0)
    headline: str = ""
    raw_score: float = Field(ge=-1.0, le=1.0)
    legit_flag: bool = False
    legitimacy_score: float = Field(default=0.0, ge=0.0, le=1.0)
    urgency_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    llm_verified: bool = False
    suggested_action: SuggestedAction = SuggestedAction.SUGGESTED_ACTION_NONE

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("symbol")
    @classmethod
    def _check_symbol(cls, v: str) -> str:
        if not CANONICAL_SYMBOL_RE.match(v):
            raise ValueError(f"Non-canonical symbol: {v!r}")
        return v

    @field_validator("suggested_action", mode="before")
    @classmethod
    def _check_action(cls, v: Any) -> SuggestedAction:
        return SuggestedAction.coerce(v, "SUGGESTED_ACTION_")


class NotificationEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    timestamp_ms: int = Field(gt=0)
    severity: NotificationSeverity
    kind: NotificationKind
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    symbol: str = ""
    client_order_id: str = ""
    payload_json: str = "{}"
    venue: Venue | Literal[""] = ""

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("severity", mode="before")
    @classmethod
    def _check_severity(cls, v: Any) -> NotificationSeverity:
        return NotificationSeverity.coerce(v, "NOTIFICATION_SEVERITY_")

    @field_validator("kind", mode="before")
    @classmethod
    def _check_kind(cls, v: Any) -> NotificationKind:
        return NotificationKind.coerce(v, "NOTIFICATION_KIND_")

    @field_validator("payload_json", mode="before")
    @classmethod
    def _coerce_payload_json(cls, v: Any) -> str:
        if v is None or v == "":
            return "{}"
        if isinstance(v, dict):
            return json.dumps(v, separators=(",", ":"), default=str)
        if isinstance(v, str):
            return v
        raise TypeError(f"payload_json must be str or dict, got {type(v).__name__}")

    @property
    def payload_dict(self) -> dict[str, Any]:
        """Safely parse `payload_json` into a Python dict."""
        if not self.payload_json:
            return {}
        try:
            parsed = json.loads(self.payload_json)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}

    @model_validator(mode="after")
    def _check_venue_required_kinds(self) -> Self:
        if self.kind in {
            NotificationKind.NOTIFICATION_KIND_FILL,
            NotificationKind.NOTIFICATION_KIND_RISK_BREACH,
            NotificationKind.NOTIFICATION_KIND_DAILY_PNL,
        } and not self.venue:
            raise ValueError(f"venue is required for NotificationKind {self.kind.name}")
        return self


class EmergencyCommandEvent(_ContractBase):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    timestamp_ms: int = Field(gt=0)
    command: EmergencyCommand
    target: CommandTarget
    requested_by_user_id: str = Field(min_length=1)
    chat_id: str = Field(min_length=1)
    venue: Venue | Literal[""] = ""

    @field_validator("event_id")
    @classmethod
    def _check_event_id(cls, v: str) -> str:
        uuid.UUID(v)
        return v

    @field_validator("command", mode="before")
    @classmethod
    def _check_cmd(cls, v: Any) -> EmergencyCommand:
        return EmergencyCommand.coerce(v, "EMERGENCY_COMMAND_")

    @field_validator("target", mode="before")
    @classmethod
    def _check_target(cls, v: Any) -> CommandTarget:
        return CommandTarget.coerce(v, "COMMAND_TARGET_")


ContractModel = (
    MarketDataEvent
    | TradeSignalEvent
    | OrderRequestEvent
    | ExecutionReportEvent
    | SentimentScoreEvent
    | NotificationEvent
    | EmergencyCommandEvent
)

SCHEMA_REGISTRY: dict[str, type[ContractModel]] = {
    f"{SCHEMA_PACKAGE}.MarketDataEvent": MarketDataEvent,
    f"{SCHEMA_PACKAGE}.TradeSignalEvent": TradeSignalEvent,
    f"{SCHEMA_PACKAGE}.OrderRequestEvent": OrderRequestEvent,
    f"{SCHEMA_PACKAGE}.ExecutionReportEvent": ExecutionReportEvent,
    f"{SCHEMA_PACKAGE}.SentimentScoreEvent": SentimentScoreEvent,
    f"{SCHEMA_PACKAGE}.NotificationEvent": NotificationEvent,
    f"{SCHEMA_PACKAGE}.EmergencyCommandEvent": EmergencyCommandEvent,
}


class StreamEnvelope(BaseModel):
    """Redis Stream entry wrapper for every XADD / XREADGROUP."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    schema_name: str = Field(alias="schema")
    schema_version: str = SCHEMA_VERSION
    content_type: str = CONTENT_TYPE_JSON
    payload: str
    event_id: str
    symbol: str = ""
    venue: str = ""
    source: str = ""

    @classmethod
    def wrap(cls, event: ContractModel) -> Self:
        schema_name = f"{SCHEMA_PACKAGE}.{type(event).__name__}"
        symbol = getattr(event, "symbol", "") or ""
        venue = getattr(event, "venue", "") or ""
        source_val = getattr(event, "source", None)
        source = SOURCE_WIRE_NAME.get(source_val, source_val.short_name) if isinstance(source_val, Source) else ""
        return cls(
            schema=schema_name,
            schema_version=SCHEMA_VERSION,
            content_type=CONTENT_TYPE_JSON,
            payload=event.model_dump_json(),
            event_id=event.event_id,
            symbol=symbol,
            venue=venue,
            source=source,
        )

    def to_redis_fields(self) -> dict[str, str]:
        return {
            "schema": self.schema_name,
            "schema_version": self.schema_version,
            "content_type": self.content_type,
            "payload": self.payload,
            "event_id": self.event_id,
            "symbol": self.symbol,
            "venue": self.venue,
            "source": self.source,
        }

    def unwrap(self) -> ContractModel:
        model_cls = SCHEMA_REGISTRY.get(self.schema_name)
        if model_cls is None:
            raise ValueError(f"Unknown envelope schema: {self.schema_name!r}")
        return model_cls.from_json_wire(self.payload)
