"""FastAPI /admin/* control & inspection router + Pydantic v2 OpenAPI contract."""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from common.admin import rate_limit_conncheck, rate_limit_get, rate_limit_post
from common.conncheck import ProbeResult, probe_public_rest, probe_public_ws
from executor.domain import (
    ActionKind,
    ExecutorError,
    OrderRequest,
    OrderStatus,
    OrderType,
    RiskParameters,
    Side,
    TimeInForce,
    Venue,
    build_flatten_client_order_id,
)

# ---------------------------------------------------------------------------
# Pydantic v2 Response / Request Models (Agent 4 & Agent 6 Compatible Contract)
# ---------------------------------------------------------------------------


class HealthzResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok"] = "ok"


class ReadyzResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "degraded"]
    venue: Venue
    db_ok: bool
    redis_ok: bool
    is_leader: bool
    fencing_token: int
    kill_armed: bool
    global_kill_armed: bool
    paused: bool


class AdminAccountResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    quote_currency: str
    equity: Decimal
    cash: Decimal
    buying_power: Decimal
    non_marginable_buying_power: Decimal
    unrealized_pnl: Decimal
    realized_pnl_today: Decimal
    realized_pnl_week: Decimal
    pattern_day_trader: bool
    trading_blocked: bool
    as_of: datetime


class AssetBalanceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset: str
    available: Decimal
    locked: Decimal
    total: Decimal


class AdminAssetsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    quote_currency: str
    assets: list[AssetBalanceModel]
    as_of: datetime


class PositionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    symbol: str
    qty: Decimal
    avg_entry_price: Decimal
    market_price: Decimal
    market_value: Decimal
    unrealized_pnl: Decimal
    side: Side


class AdminPositionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    quote_currency: str
    positions: list[PositionModel]
    as_of: datetime


class OpenOrderModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_order_id: str
    venue_client_id: str
    broker_order_id: str = ""
    symbol: str
    side: Side
    order_type: OrderType
    type: OrderType
    time_in_force: TimeInForce
    status: OrderStatus
    ordered_qty: Decimal | None
    ordered_notional: Decimal | None
    filled_qty: Decimal
    remaining_qty: Decimal
    avg_fill_price: Decimal
    limit_price: Decimal | None
    created_at: datetime
    updated_at: datetime


class AdminOrdersResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    quote_currency: str
    orders: list[OpenOrderModel]
    as_of: datetime


class ActionRecordModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    timestamp: datetime
    ts: str
    kind: ActionKind
    symbol: str
    side: Side
    qty: Decimal
    price: Decimal
    fee: Decimal
    exec_id: str | None = ""
    client_order_id: str
    broker_order_id: str | None = None
    status: OrderStatus
    reason: str | None = None
    reject_reason: str = ""


class AdminActionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    actions: list[ActionRecordModel]
    as_of: datetime


class AdminKillSwitchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    armed: bool
    venue_armed: bool
    global_armed: bool
    effective_armed: bool


class AdminKillRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    event_id: str = Field(
        ..., min_length=8, description="Idempotency UUID from operator /kill or /kill_venue"
    )
    reason: str = "telegram_operator"
    requested_by_user_id: str = ""
    scope: Literal["global", "venue"] = "venue"


class AdminKillResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    scope: Literal["global", "venue"]
    armed: bool
    global_armed: bool
    canceled: int
    flatten_submitted: int
    flatten_client_order_ids: list[str]
    errors: list[str]


class AdminKillResetRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    reason: str = "manual_operator_reset"
    requested_by: str = ""


class AdminConncheckResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: Venue
    signed: bool
    ok: bool
    results: list[ProbeResult]


# Prompt / Agent 6 naming aliases
AccountAdminResponse = AdminAccountResponse
AssetBalance = AssetBalanceModel
AssetBalanceItem = AssetBalanceModel
PositionItem = PositionModel
OrderSummary = OpenOrderModel
ActionFillItem = ActionRecordModel
KillSwitchStatusResponse = AdminKillSwitchResponse
KillRequest = AdminKillRequest
KillResponse = AdminKillResponse
KillResetRequest = AdminKillResetRequest


# ---------------------------------------------------------------------------
# Security & Default Conncheck Runner
# ---------------------------------------------------------------------------


def verify_ops_token(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    expected = request.app.state.settings.ops_control_token.get_secret_value()
    if not expected or not authorization:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
    provided = parts[1].strip()
    if not provided or not secrets.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")


async def default_conncheck_runner(
    *, venue: Venue, adapter: Any, signed: bool
) -> list[ProbeResult]:
    """Run public probes and optionally adapter-level signed REST/WS probes."""
    tasks: list[Any] = [
        probe_public_rest(venue.value),
        probe_public_ws(venue.value),
    ]
    if signed:
        tasks.append(adapter.probe_signed_rest())
        tasks.append(adapter.probe_private_ws())
    raw = await asyncio.gather(*tasks)
    return [r for r in raw if r is not None]


admin_router = APIRouter(
    prefix="/admin",
    dependencies=[Depends(verify_ops_token)],
    tags=["admin"],
)


@admin_router.get(
    "/account",
    response_model=AdminAccountResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_account(request: Request) -> AdminAccountResponse:
    summary = await request.app.state.adapter.get_account()
    return AdminAccountResponse(
        venue=summary.venue,
        quote_currency=summary.quote_currency,
        equity=summary.equity,
        cash=summary.cash,
        buying_power=summary.buying_power,
        non_marginable_buying_power=summary.non_marginable_buying_power,
        unrealized_pnl=summary.unrealized_pnl,
        realized_pnl_today=summary.realized_pnl_today,
        realized_pnl_week=summary.realized_pnl_week,
        pattern_day_trader=summary.pattern_day_trader,
        trading_blocked=summary.trading_blocked,
        as_of=summary.as_of,
    )


@admin_router.get(
    "/assets",
    response_model=AdminAssetsResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_assets(request: Request) -> AdminAssetsResponse:
    venue: Venue = request.app.state.venue
    balances = await request.app.state.adapter.get_assets()
    return AdminAssetsResponse(
        venue=venue,
        quote_currency=venue.quote_currency,
        assets=[
            AssetBalanceModel(
                asset=b.asset, available=b.available, locked=b.locked, total=b.total
            )
            for b in balances
        ],
        as_of=datetime.now(UTC),
    )


@admin_router.get(
    "/positions",
    response_model=AdminPositionsResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_positions(request: Request) -> AdminPositionsResponse:
    venue: Venue = request.app.state.venue
    positions = await request.app.state.adapter.get_positions()
    return AdminPositionsResponse(
        venue=venue,
        quote_currency=venue.quote_currency,
        positions=[
            PositionModel(
                venue=p.venue,
                symbol=p.symbol,
                qty=p.qty,
                avg_entry_price=p.avg_entry_price,
                market_price=p.market_price,
                market_value=p.market_value,
                unrealized_pnl=p.unrealized_pnl,
                side=p.side,
            )
            for p in positions
        ],
        as_of=datetime.now(UTC),
    )


@admin_router.get(
    "/orders",
    response_model=AdminOrdersResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_orders(request: Request) -> AdminOrdersResponse:
    venue: Venue = request.app.state.venue
    open_orders = await request.app.state.order_store.list_open_orders(venue=venue)
    return AdminOrdersResponse(
        venue=venue,
        quote_currency=venue.quote_currency,
        orders=[
            OpenOrderModel(
                client_order_id=o.client_order_id,
                venue_client_id=o.venue_client_id,
                broker_order_id=o.broker_order_id or "",
                symbol=o.symbol,
                side=o.side,
                order_type=o.order_type,
                type=o.order_type,
                time_in_force=o.time_in_force,
                status=o.status,
                ordered_qty=o.ordered_qty if o.ordered_qty is not None else Decimal(0),
                ordered_notional=o.ordered_notional,
                filled_qty=o.filled_qty,
                remaining_qty=o.remaining_qty,
                avg_fill_price=o.avg_fill_price,
                limit_price=o.limit_price,
                created_at=o.created_at,
                updated_at=o.updated_at,
            )
            for o in open_orders
        ],
        as_of=datetime.now(UTC),
    )


def _to_action_model(a: Any) -> ActionRecordModel:
    return ActionRecordModel(
        venue=a.venue,
        timestamp=a.timestamp,
        ts=a.timestamp.isoformat(),
        kind=a.kind,
        symbol=a.symbol,
        side=a.side,
        qty=a.qty,
        price=a.price,
        fee=a.fee,
        exec_id=a.exec_id or "",
        client_order_id=a.client_order_id,
        broker_order_id=a.broker_order_id,
        status=a.status,
        reason=a.reason,
        reject_reason=a.reason or "",
    )


@admin_router.get(
    "/actions",
    response_model=AdminActionsResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_actions(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> AdminActionsResponse:
    venue: Venue = request.app.state.venue
    actions = await request.app.state.adapter.list_recent_actions(limit=limit, fills_only=False)
    return AdminActionsResponse(
        venue=venue,
        actions=[_to_action_model(a) for a in actions],
        as_of=datetime.now(UTC),
    )


@admin_router.get(
    "/fills",
    response_model=AdminActionsResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_fills(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> AdminActionsResponse:
    venue: Venue = request.app.state.venue
    actions = await request.app.state.adapter.list_recent_actions(limit=limit, fills_only=True)
    return AdminActionsResponse(
        venue=venue,
        actions=[_to_action_model(a) for a in actions],
        as_of=datetime.now(UTC),
    )


@admin_router.get(
    "/kill-switch",
    response_model=AdminKillSwitchResponse,
    dependencies=[Depends(rate_limit_get)],
)
async def get_admin_kill_switch(request: Request) -> AdminKillSwitchResponse:
    ks = request.app.state.kill_switch
    venue_armed, global_armed = await ks.get_states()
    effective = venue_armed or global_armed
    return AdminKillSwitchResponse(
        venue=request.app.state.venue,
        armed=effective,
        venue_armed=venue_armed,
        global_armed=global_armed,
        effective_armed=effective,
    )


@admin_router.post(
    "/kill",
    response_model=AdminKillResponse,
    dependencies=[Depends(rate_limit_post)],
)
@admin_router.post(
    "/flatten",
    response_model=AdminKillResponse,
    dependencies=[Depends(rate_limit_post)],
)
async def post_admin_kill(body: AdminKillRequest, request: Request) -> AdminKillResponse:
    """Arm kill switch (venue or global), cancel open orders, and flatten positions."""
    venue: Venue = request.app.state.venue
    ks = request.app.state.kill_switch
    adapter = request.app.state.adapter
    oms = request.app.state.oms

    await ks.arm_venue(reason=body.reason, requested_by=body.requested_by_user_id)
    if body.scope == "global":
        await ks.arm_global(reason=body.reason, requested_by=body.requested_by_user_id)

    errors: list[str] = []
    canceled = 0
    try:
        canceled = await adapter.cancel_all_open_orders()
    except (ExecutorError, httpx.HTTPError, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        errors.append(f"cancel_all_open_orders: {exc}")

    flatten_ids: list[str] = []
    try:
        positions = await adapter.get_positions()
    except (ExecutorError, httpx.HTTPError, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        positions = []
        errors.append(f"get_positions: {exc}")

    for pos in positions:
        if pos.qty <= Decimal(0):
            continue
        clid = build_flatten_client_order_id(pos.symbol, body.event_id, venue)
        flatten_req = OrderRequest(
            event_id=body.event_id,
            client_order_id=clid,
            signal_id=None,
            venue=venue,
            symbol=pos.symbol,
            side=Side.SELL,
            order_type=OrderType.MARKET,
            quantity=pos.qty,
            notional=None,
            limit_price=None,
            time_in_force=TimeInForce.IOC,
            risk=RiskParameters(reduce_only=True),
            intent_at=datetime.now(UTC),
        )
        try:
            await oms.submit_flatten_bypass_kill(flatten_req)
            flatten_ids.append(clid)
        except (
            ExecutorError,
            httpx.HTTPError,
            OSError,
            TimeoutError,
            ValueError,
            RuntimeError,
        ) as exc:
            errors.append(f"flatten {pos.symbol} ({clid}): {exc}")

    _, global_armed = await ks.get_states()
    await request.app.state.notify_pub.publish_risk_breach(
        venue=venue,
        reason="OPERATOR_KILL",
        detail=f"scope={body.scope} canceled={canceled} flatten_submitted={len(flatten_ids)}",
        client_order_id=",".join(flatten_ids),
        symbol="ALL",
        critical=True,
    )
    return AdminKillResponse(
        venue=venue,
        scope=body.scope,
        armed=True,
        global_armed=global_armed,
        canceled=canceled,
        flatten_submitted=len(flatten_ids),
        flatten_client_order_ids=flatten_ids,
        errors=errors,
    )


@admin_router.post(
    "/kill-switch/reset",
    response_model=AdminKillSwitchResponse,
    dependencies=[Depends(rate_limit_post)],
)
async def post_admin_kill_reset(
    body: AdminKillResetRequest, request: Request
) -> AdminKillSwitchResponse:
    ks = request.app.state.kill_switch
    await ks.reset_venue(reason=body.reason, requested_by=body.requested_by)
    venue_armed, global_armed = await ks.get_states()
    effective = venue_armed or global_armed
    return AdminKillSwitchResponse(
        venue=request.app.state.venue,
        armed=effective,
        venue_armed=venue_armed,
        global_armed=global_armed,
        effective_armed=effective,
    )


@admin_router.get(
    "/conncheck",
    response_model=AdminConncheckResponse,
    dependencies=[Depends(rate_limit_conncheck)],
)
async def get_admin_conncheck(
    request: Request,
    signed: Annotated[bool, Query()] = False,
) -> AdminConncheckResponse:
    venue: Venue = request.app.state.venue
    adapter = request.app.state.adapter
    runner = getattr(request.app.state, "conncheck_runner", None) or default_conncheck_runner
    results = await runner(venue=venue, adapter=adapter, signed=signed)
    return AdminConncheckResponse(
        venue=venue,
        signed=signed,
        ok=all(r.ok or r.skipped for r in results),
        results=results,
    )
