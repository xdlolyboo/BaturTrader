"""Pydantic v2 client models matching Agent 4 executor and Agent 3 engine admin APIs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from common.contracts import OrderStatus, OrderType, Side
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from telegram_gw.venue import VenueId

QuoteCurrency = Literal["USD", "USDT"]


def _coerce_side(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        token = value.strip().upper()
        if token.isdigit():
            return Side(int(token)).name.removeprefix("SIDE_")
        return token.removeprefix("SIDE_")
    if isinstance(value, int) and not isinstance(value, bool):
        return Side(value).name.removeprefix("SIDE_")
    return str(value)


def _coerce_order_type(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        token = value.strip().upper()
        if token.isdigit():
            return OrderType(int(token)).name.removeprefix("ORDER_TYPE_")
        return token.removeprefix("ORDER_TYPE_")
    if isinstance(value, int) and not isinstance(value, bool):
        return OrderType(value).name.removeprefix("ORDER_TYPE_")
    return str(value)


def _coerce_order_status(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        token = value.strip().upper()
        if token.isdigit():
            return OrderStatus(int(token)).name.removeprefix("ORDER_STATUS_")
        return token.removeprefix("ORDER_STATUS_")
    if isinstance(value, int) and not isinstance(value, bool):
        return OrderStatus(value).name.removeprefix("ORDER_STATUS_")
    return str(value)


class AdminHealthResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str = "ok"
    venue: VenueId | None = None


class AdminKillSwitchResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    venue: VenueId
    armed: bool
    venue_armed: bool = False
    global_armed: bool = False
    reason: str | None = None


class AdminAccountResponse(BaseModel):
    """Agent 4 GET /admin/account response model (daily and weekly realized PnL)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    venue: VenueId
    currency: QuoteCurrency = Field(
        default="USDT",
        validation_alias=AliasChoices("currency", "quote_currency"),
    )
    equity: Decimal
    cash: Decimal
    buying_power: Decimal = Decimal(0)
    non_marginable_buying_power: Decimal | None = None
    unrealized_pnl: Decimal
    realized_pnl_today: Decimal
    realized_pnl_week: Decimal = Decimal("0.00")
    pattern_day_trader: bool = False
    trading_blocked: bool = False
    as_of: datetime | str | None = None


class AdminAssetBalance(BaseModel):
    model_config = ConfigDict(extra="ignore")

    asset: str
    available: Decimal
    locked: Decimal = Decimal(0)
    total: Decimal | None = None

    @property
    def total_balance(self) -> Decimal:
        return self.total if self.total is not None else (self.available + self.locked)


AssetBalanceItem = AdminAssetBalance


class AdminAssetsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    venue: VenueId
    quote_currency: QuoteCurrency = "USDT"
    assets: list[AdminAssetBalance] = Field(default_factory=list)
    as_of: datetime | str | None = None


class AdminPosition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    venue: VenueId | None = None
    symbol: str
    qty: Decimal
    avg_entry_price: Decimal = Decimal(0)
    market_price: Decimal = Decimal(0)
    market_value: Decimal = Decimal(0)
    unrealized_pnl: Decimal = Decimal(0)
    side: str = "BUY"

    @field_validator("side", mode="before")
    @classmethod
    def _norm_side(cls, v: Any) -> str:
        return _coerce_side(v)


PositionItem = AdminPosition


class AdminPositionsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    venue: VenueId
    quote_currency: QuoteCurrency | None = None
    positions: list[AdminPosition] = Field(default_factory=list)
    as_of: datetime | str | None = None


class AdminOrder(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    client_order_id: str
    broker_order_id: str | None = ""
    symbol: str
    side: str
    type: str = Field(
        default="MARKET",
        validation_alias=AliasChoices("type", "order_type"),
    )
    status: str
    ordered_qty: Decimal | None = None
    ordered_notional: Decimal | None = None
    filled_qty: Decimal = Decimal(0)
    remaining_qty: Decimal | None = None
    avg_fill_price: Decimal | None = None
    limit_price: Decimal | None = None
    updated_at: datetime | str = ""

    @field_validator("side", mode="before")
    @classmethod
    def _norm_side(cls, v: Any) -> str:
        return _coerce_side(v)

    @field_validator("type", mode="before")
    @classmethod
    def _norm_type(cls, v: Any) -> str:
        return _coerce_order_type(v)

    @field_validator("status", mode="before")
    @classmethod
    def _norm_status(cls, v: Any) -> str:
        return _coerce_order_status(v)


OpenOrderItem = AdminOrder


class AdminOrdersResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    venue: VenueId
    quote_currency: QuoteCurrency | None = None
    orders: list[AdminOrder] = Field(default_factory=list)
    as_of: datetime | str | None = None


class AdminActionItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    ts: datetime | str = Field(
        default="",
        validation_alias=AliasChoices("ts", "timestamp"),
    )
    kind: str
    symbol: str
    side: str
    qty: Decimal
    price: Decimal | None = None
    fee: Decimal | None = None
    exec_id: str | None = ""
    client_order_id: str
    broker_order_id: str | None = ""
    status: str
    reject_reason: str | None = Field(
        default="",
        validation_alias=AliasChoices("reject_reason", "reason"),
    )

    @field_validator("side", mode="before")
    @classmethod
    def _norm_side(cls, v: Any) -> str:
        return _coerce_side(v)

    @field_validator("status", mode="before")
    @classmethod
    def _norm_status(cls, v: Any) -> str:
        return _coerce_order_status(v)


ActionItem = AdminActionItem


class AdminActionsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    venue: VenueId
    actions: list[AdminActionItem] = Field(default_factory=list)
    as_of: datetime | str | None = None


class AdminKillRequest(BaseModel):
    """POST /admin/kill payload sent by Agent 6 to Agent 4."""

    reason: str = "telegram_operator"
    requested_by_user_id: str
    event_id: str
    scope: Literal["global", "venue"] = "global"


class AdminKillResponse(BaseModel):
    """POST /admin/kill response from Agent 4 with suffixed flatten_client_order_ids."""

    model_config = ConfigDict(extra="ignore")

    venue: VenueId
    scope: Literal["global", "venue"] | None = None
    armed: bool
    global_armed: bool = False
    canceled: int = 0
    flatten_submitted: int = 0
    flatten_client_order_ids: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class EngineHealthResponse(BaseModel):
    """Agent 3 GET /healthz response."""

    model_config = ConfigDict(extra="ignore")

    status: str = "ok"
    ok: bool = True
    paused: bool | None = None
    killed: bool | None = None
    last_bar_age_ms: int | None = None
    venues: dict[str, Any] = Field(default_factory=dict)


class EngineLaneStatus(BaseModel):
    """Per-venue lane state from Agent 3 GET /admin/lanes."""

    model_config = ConfigDict(extra="ignore")

    venue: str
    halted: bool = False
    global_killed: bool = False
    paused: bool = False
    redis_degraded: bool = False
    last_bar_ts_ms: int | None = None
    open_positions: dict[str, Any] = Field(default_factory=dict)
    pending_orders: list[dict[str, Any]] = Field(default_factory=list)
    warmup_bars: dict[str, int] = Field(default_factory=dict)


class EngineLanesResponse(BaseModel):
    """Agent 3 GET /admin/lanes response."""

    model_config = ConfigDict(extra="ignore")

    service: str = "engine"
    is_leader: bool = False
    fencing_token: int = 0
    global_killed: bool = False
    paused: bool = False
    redis_degraded: bool = False
    lanes: dict[str, EngineLaneStatus] = Field(default_factory=dict)
