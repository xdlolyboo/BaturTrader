"""Redis Streams ingress consumers and egress publishers for single-venue executor."""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import structlog
from redis.asyncio import Redis

from common.bus import (
    ack_envelopes,
    ensure_consumer_group,
    publish_envelope,
    read_group_envelopes,
    xautoclaim_envelopes,
)
from common.contracts import (
    CommandTarget,
    EmergencyCommand,
    EmergencyCommandEvent,
    ExecutionReportEvent,
    NotificationEvent,
    NotificationKind,
    NotificationSeverity,
    OrderRequestEvent,
)
from common.contracts import (
    OrderStatus as ContractOrderStatus,
)
from executor.domain import (
    AccountSummary,
    ExecutionReport,
    IdempotentReplayError,
    OrderRequest,
    OrderState,
    OrderStatus,
    OrderType,
    RiskParameters,
    RiskRejectedError,
    Side,
    SubmitInDoubtError,
    TimeInForce,
    Venue,
)

log = structlog.get_logger(__name__)

ORDERS_REPORTS_STREAM = "orders.reports"
NOTIFICATIONS_STREAM = "notifications.outbound"
EMERGENCY_STREAM = "control.emergency"


def order_requests_stream(venue: Venue) -> str:
    return f"orders.requests.{venue.value}"


def consumer_group_name(venue: Venue) -> str:
    return f"cg-executor-{venue.value}"


def _to_contract_status(status: OrderStatus) -> ContractOrderStatus:
    return ContractOrderStatus.coerce(status.value, "ORDER_STATUS_")


def _order_request_from_event(ev: OrderRequestEvent) -> OrderRequest:
    side_str = ev.action.name.removeprefix("SIDE_")
    type_str = ev.order_type.name.removeprefix("ORDER_TYPE_")
    tif_str = ev.time_in_force.name.removeprefix("TIME_IN_FORCE_")
    if tif_str == "UNSPECIFIED":
        tif_str = "GTC"
    return OrderRequest(
        event_id=ev.event_id,
        client_order_id=ev.client_order_id,
        signal_id=ev.signal_id or None,
        venue=Venue(ev.venue),
        symbol=ev.symbol,
        side=Side(side_str),
        order_type=OrderType(type_str),
        quantity=ev.quantity,
        notional=ev.notional,
        limit_price=ev.limit_price,
        time_in_force=TimeInForce(tif_str),
        risk=RiskParameters(
            max_notional=ev.risk_parameters.max_notional,
            max_deviation_bps=ev.risk_parameters.max_deviation_bps,
            reduce_only=ev.risk_parameters.reduce_only,
            kill_switch_exempt=ev.risk_parameters.kill_switch_exempt,
        ),
        intent_at=datetime.fromtimestamp(ev.timestamp_ms / 1000.0, tz=UTC),
    )


class ReportPublisher:
    """Publishes ExecutionReportEvent to Redis stream orders.reports."""

    def __init__(self, redis: Redis, *, stream: str = ORDERS_REPORTS_STREAM) -> None:
        self.redis = redis
        self.stream = stream

    async def publish_from_state(
        self,
        state: OrderState,
        *,
        report: ExecutionReport | None = None,
    ) -> str:
        ts_ms = int(
            (report.timestamp if report is not None else state.updated_at).timestamp() * 1000
        )
        event = ExecutionReportEvent(
            event_id=str(uuid4()),
            client_order_id=state.client_order_id,
            broker_order_id=state.broker_order_id or "",
            exec_id=report.exec_id if report is not None else "",
            symbol=state.symbol,
            status=_to_contract_status(state.status),
            filled_qty=state.filled_qty,
            remaining_qty=state.remaining_qty,
            avg_fill_price=state.avg_fill_price,
            last_fill_price=report.last_price if report is not None else Decimal(0),
            last_fill_qty=report.last_qty if report is not None else Decimal(0),
            fee=report.fee if report is not None else Decimal(0),
            reject_reason=state.reject_reason or "",
            timestamp_ms=max(1, ts_ms),
            venue=state.venue.value,  # type: ignore[arg-type]
        )
        return await publish_envelope(self.redis, self.stream, event)


class NotificationPublisher:
    """Publishes NotificationEvent to Redis stream notifications.outbound."""

    def __init__(self, redis: Redis, *, stream: str = NOTIFICATIONS_STREAM) -> None:
        self.redis = redis
        self.stream = stream

    async def publish_fill(
        self,
        *,
        venue: Venue,
        state: OrderState,
        last_qty: Decimal,
        last_price: Decimal,
        fee: Decimal,
    ) -> str:
        qty_str = format(last_qty.normalize(), "f") if last_qty != Decimal(0) else "0"
        filled_str = (
            format(state.filled_qty.normalize(), "f")
            if state.filled_qty != Decimal(0)
            else "0"
        )
        px_str = f"{last_price:.2f}" if abs(last_price) >= Decimal(100) else format(last_price.normalize(), "f")
        avg_px_str = (
            f"{state.avg_fill_price:.2f}"
            if abs(state.avg_fill_price) >= Decimal(100)
            else format(state.avg_fill_price.normalize(), "f")
        )
        fee_str = format(fee.normalize(), "f") if fee != Decimal(0) else "0"
        payload = {
            "venue": venue.value,
            "symbol": state.symbol,
            "side": state.side.value,
            "last_qty": qty_str,
            "last_price": px_str,
            "filled_qty": filled_str,
            "avg_fill_price": avg_px_str,
            "fee": fee_str,
            "status": state.status.value,
        }
        event = NotificationEvent(
            event_id=str(uuid4()),
            timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
            severity=NotificationSeverity.INFO,
            kind=NotificationKind.FILL,
            title=f"{venue.value} {state.side.value} {state.symbol} {state.status.value}",
            body=(
                f"qty={qty_str} @ {px_str} "
                f"(client_order_id={state.client_order_id})"
            ),
            symbol=state.symbol,
            client_order_id=state.client_order_id,
            payload_json=json.dumps(payload, separators=(",", ":")),
            venue=venue.value,  # type: ignore[arg-type]
        )
        return await publish_envelope(self.redis, self.stream, event)

    async def publish_risk_breach(
        self,
        *,
        venue: Venue,
        reason: str,
        detail: str,
        client_order_id: str,
        symbol: str,
        critical: bool = False,
    ) -> str:
        payload = {
            "venue": venue.value,
            "reason": reason,
            "detail": detail,
            "symbol": symbol,
            "client_order_id": client_order_id,
        }
        event = NotificationEvent(
            event_id=str(uuid4()),
            timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
            severity=(
                NotificationSeverity.CRITICAL if critical else NotificationSeverity.WARN
            ),
            kind=NotificationKind.RISK_BREACH,
            title=f"{venue.value} risk breach: {reason}",
            body=detail or reason,
            symbol=symbol,
            client_order_id=client_order_id,
            payload_json=json.dumps(payload, separators=(",", ":")),
            venue=venue.value,  # type: ignore[arg-type]
        )
        return await publish_envelope(self.redis, self.stream, event)

    async def publish_daily_pnl(self, account: AccountSummary) -> str:
        eq = f"{account.equity:.2f}"
        upnl = f"{account.unrealized_pnl:.2f}"
        pnl_1d = f"{account.realized_pnl_today:.2f}"
        pnl_7d = f"{account.realized_pnl_week:.2f}"
        payload = {
            "venue": account.venue.value,
            "currency": account.quote_currency,
            "equity": eq,
            "unrealized_pnl": upnl,
            "realized_pnl_today": pnl_1d,
            "realized_pnl_week": pnl_7d,
        }
        event = NotificationEvent(
            event_id=str(uuid4()),
            timestamp_ms=int(account.as_of.timestamp() * 1000),
            severity=NotificationSeverity.INFO,
            kind=NotificationKind.DAILY_PNL,
            title=f"{account.venue.value} PnL summary",
            body=(
                f"Equity: {account.equity:,.2f} {account.quote_currency} | "
                f"Today: {account.realized_pnl_today:+,.2f} | "
                f"Week: {account.realized_pnl_week:+,.2f}"
            ),
            payload_json=json.dumps(payload, separators=(",", ":")),
            venue=account.venue.value,  # type: ignore[arg-type]
        )
        return await publish_envelope(self.redis, self.stream, event)

    async def publish_system(
        self,
        *,
        venue: Venue,
        severity: str,
        title: str,
        body: str,
        reason: str = "",
    ) -> str:
        payload = {"venue": venue.value, "reason": reason}
        event = NotificationEvent(
            event_id=str(uuid4()),
            timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
            severity=NotificationSeverity.coerce(severity, "NOTIFICATION_SEVERITY_"),
            kind=NotificationKind.SYSTEM,
            title=title,
            body=body or title,
            payload_json=json.dumps(payload, separators=(",", ":")),
            venue=venue.value,  # type: ignore[arg-type]
        )
        return await publish_envelope(self.redis, self.stream, event)


class EgressPublishers:
    """Bundled egress publishers for reports and notifications."""

    def __init__(self, redis: Redis) -> None:
        self.reports = ReportPublisher(redis)
        self.notifications = NotificationPublisher(redis)


class OrderRequestConsumer:
    """Consumes `orders.requests.{venue}` as `cg-executor-{venue}` while leader."""

    def __init__(
        self,
        *,
        redis: Redis,
        venue: Venue,
        oms: Any,
        consumer_name: str,
        block_ms: int = 1000,
    ) -> None:
        self.redis = redis
        self.venue = venue
        self.oms = oms
        self.stream = order_requests_stream(venue)
        self.group = consumer_group_name(venue)
        self.consumer_name = consumer_name
        self.block_ms = block_ms
        self._draining = False

    def stop_draining(self) -> None:
        self._draining = True

    async def ensure_group(self) -> None:
        await ensure_consumer_group(self.redis, self.stream, self.group, start_id="0")

    async def process_once(self) -> int:
        if self._draining or self.oms.draining or not self.oms.lease.is_leader:
            return 0
        claimed = await xautoclaim_envelopes(
            self.redis,
            self.stream,
            self.group,
            self.consumer_name,
            OrderRequestEvent,
            min_idle_time_ms=30000,
            count=20,
        )
        entries = claimed + await read_group_envelopes(
            self.redis,
            self.stream,
            self.group,
            self.consumer_name,
            OrderRequestEvent,
            count=20,
            block_ms=self.block_ms,
        )
        processed = 0
        for entry_id, ev in entries:
            if self._draining or self.oms.draining or not self.oms.lease.is_leader:
                break
            req = _order_request_from_event(ev)
            try:
                await self.oms.handle_intent(req)
                await ack_envelopes(self.redis, self.stream, self.group, entry_id)
                processed += 1
            except (IdempotentReplayError, RiskRejectedError):
                await ack_envelopes(self.redis, self.stream, self.group, entry_id)
                processed += 1
            except SubmitInDoubtError:
                log.warning(
                    "order_request_left_pending_in_doubt",
                    stream=self.stream,
                    entry_id=entry_id,
                    client_order_id=req.client_order_id,
                )
        return processed

    async def run_forever(self) -> None:
        await self.ensure_group()
        while not self._draining and not self.oms.draining and self.oms.lease.is_leader:
            await self.process_once()


class EmergencyControlConsumer:
    """Consumes `control.emergency` as `cg-executor-{venue}` (always active)."""

    def __init__(
        self,
        *,
        redis: Redis,
        venue: Venue,
        kill_switch: Any,
        pause_mgr: Any,
        adapter: Any,
        notify_pub: NotificationPublisher,
        consumer_name: str,
        block_ms: int = 1000,
    ) -> None:
        self.redis = redis
        self.venue = venue
        self.kill_switch = kill_switch
        self.pause_mgr = pause_mgr
        self.adapter = adapter
        self.notify_pub = notify_pub
        self.stream = EMERGENCY_STREAM
        self.group = consumer_group_name(venue)
        self.consumer_name = consumer_name
        self.block_ms = block_ms
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    async def ensure_group(self) -> None:
        await ensure_consumer_group(self.redis, self.stream, self.group, start_id="0")

    async def process_once(self) -> int:
        if self._stopped:
            return 0
        entries = await read_group_envelopes(
            self.redis,
            self.stream,
            self.group,
            self.consumer_name,
            EmergencyCommandEvent,
            count=20,
            block_ms=self.block_ms,
        )
        processed = 0
        for entry_id, ev in entries:
            if ev.target in {CommandTarget.EXECUTOR, CommandTarget.BOTH} and (
                not ev.venue or ev.venue == self.venue.value
            ):
                if ev.command == EmergencyCommand.KILL:
                    if not ev.venue:
                        await self.kill_switch.arm_global(
                            reason="control.emergency:KILL",
                            requested_by=ev.requested_by_user_id,
                        )
                    else:
                        await self.kill_switch.arm_venue(
                            reason="control.emergency:KILL",
                            requested_by=ev.requested_by_user_id,
                        )
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(
                            self.adapter.cancel_all_open_orders(), timeout=8.0
                        )
                    await self.notify_pub.publish_risk_breach(
                        venue=self.venue,
                        reason="EMERGENCY_KILL_BUS",
                        detail=f"requested_by={ev.requested_by_user_id}",
                        client_order_id="",
                        symbol="ALL",
                        critical=True,
                    )
                elif ev.command == EmergencyCommand.PAUSE:
                    await self.pause_mgr.set_paused(True)
                elif ev.command == EmergencyCommand.RESUME:
                    await self.pause_mgr.set_paused(False)
            await ack_envelopes(self.redis, self.stream, self.group, entry_id)
            processed += 1
        return processed

    async def run_forever(self) -> None:
        await self.ensure_group()
        while not self._stopped:
            await self.process_once()
