"""Outbound notifications consumer (`cg-telegram` on `notifications.outbound`) and daily digest."""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime
from typing import Any

import structlog
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from pydantic import ValidationError
from redis.exceptions import RedisError

from common.bus import (
    ack_envelopes,
    ensure_consumer_group,
    read_group_envelopes,
    xautoclaim_envelopes,
)
from common.contracts import NotificationEvent, NotificationKind, NotificationSeverity
from telegram_gw.dedup import (
    claim_daily_digest,
    claim_fill_alert,
    claim_notification_event,
    is_recent_operator_command,
)
from telegram_gw.templates import (
    format_daily_digest,
    format_notification_event,
    send_or_edit_md_v2,
)
from telegram_gw.venue import CANONICAL_VENUES, VenueId

log = structlog.get_logger(__name__)


def resolve_notification_venue(event: NotificationEvent) -> str:
    """Resolve venue from `NotificationEvent.venue` (primary) or `event.payload_dict['venue']`.

    Never guesses a venue from a trading symbol.
    """
    venue = (event.venue or "").strip().lower()
    if not venue:
        venue = str(event.payload_dict.get("venue", "")).strip().lower()
    return venue if venue in CANONICAL_VENUES else "unknown"


async def _send_with_retry_after(ctx: Any, text: str) -> None:
    while True:
        try:
            await send_or_edit_md_v2(
                ctx.bot,
                chat_id=ctx.settings.telegram_chat_id,
                text=text,
            )
            return
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + random.uniform(0.1, 0.5))


async def process_notification_event(ctx: Any, event: NotificationEvent) -> bool:
    """Deduplicate, resolve venue, and dispatch a single NotificationEvent to Telegram.

    Returns True if a Telegram message was sent, False if suppressed/deduped.
    """
    payload = event.payload_dict

    if event.kind == NotificationKind.COMMAND_ACK and payload.get("source") == "telegram":
        return False

    if event.kind == NotificationKind.SYSTEM:
        cmd = str(payload.get("command", "")).strip().upper()
        if cmd in {"PAUSE", "RESUME", "KILL"} and await is_recent_operator_command(
            ctx.redis, cmd
        ):
            return False

    if not await claim_notification_event(ctx.redis, event.event_id):
        return False

    venue = resolve_notification_venue(event)
    if venue == "unknown" and event.kind in {
        NotificationKind.FILL,
        NotificationKind.RISK_BREACH,
        NotificationKind.DAILY_PNL,
    }:
        log.warning("telegram_missing_venue_total", event_id=event.event_id, kind=event.kind.name)

    if event.kind == NotificationKind.FILL:
        coid = event.client_order_id or str(payload.get("client_order_id", event.event_id))
        exec_id = str(payload.get("exec_id", ""))
        fill_status = str(payload.get("status", "FILLED"))
        if not await claim_fill_alert(ctx.redis, venue, coid, exec_id, fill_status):
            return False

    text = format_notification_event(event, venue=venue)
    if not text:
        return False

    if event.severity == NotificationSeverity.CRITICAL and event.kind == NotificationKind.RISK_BREACH:
        await _send_with_retry_after(ctx, text)
    else:
        await _send_with_retry_after(ctx, text)
    return True


async def run_notifications_consumer(ctx: Any) -> None:
    """Consume `notifications.outbound` under `cg-telegram` while `lease:telegram` is held."""
    stream = "notifications.outbound"
    group = "cg-telegram"
    await ensure_consumer_group(ctx.redis, stream=stream, group=group, start_id="$")
    consumer_name = f"telegram-{ctx.lease.instance_id[:8]}"

    pending = await xautoclaim_envelopes(
        ctx.redis,
        stream=stream,
        group=group,
        consumer=consumer_name,
        model_cls=NotificationEvent,
        min_idle_time_ms=30000,
        count=20,
    )
    for msg_id, event in pending:
        try:
            await process_notification_event(ctx, event)
            await ack_envelopes(ctx.redis, stream, group, msg_id)
        except (RedisError, TelegramAPIError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("notification_pending_dispatch_error", msg_id=msg_id, error=str(exc))

    while ctx.lease.is_held:
        try:
            entries = await read_group_envelopes(
                ctx.redis,
                stream=stream,
                group=group,
                consumer=consumer_name,
                model_cls=NotificationEvent,
                count=20,
                block_ms=2000,
            )
        except asyncio.CancelledError:
            raise
        except (RedisError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("notifications_xreadgroup_error", error=str(exc))
            await asyncio.sleep(1.0)
            continue

        for msg_id, event in entries:
            try:
                await process_notification_event(ctx, event)
                await ack_envelopes(ctx.redis, stream, group, msg_id)
            except asyncio.CancelledError:
                raise
            except (RedisError, TelegramAPIError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
                log.error("notification_dispatch_error", msg_id=msg_id, error=str(exc))


async def emit_daily_digest_snapshot(ctx: Any) -> bool:
    """Fetch `/admin/account` for all 4 venues and send the daily digest once per UTC day."""
    utc_date = datetime.now(UTC).strftime("%Y-%m-%d")
    if not await claim_daily_digest(ctx.redis, utc_date):
        return False
    accounts: dict[VenueId, Any] = await ctx.executors.fanout(ctx.executors.get_account)
    text = format_daily_digest(accounts)
    await _send_with_retry_after(ctx, text)
    return True


def _parse_cron_hm(expr: str) -> tuple[int, int]:
    parts = expr.strip().split()
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        return int(parts[1]), int(parts[0])
    return 0, 5


async def run_digest_fallback_scheduler(ctx: Any) -> None:
    """Periodic UTC scheduler emitting a 4-venue daily digest if not yet sent today."""
    target_hour, target_minute = _parse_cron_hm(ctx.settings.telegram_digest_cron)
    while ctx.lease.is_held:
        try:
            now = datetime.now(UTC)
            if now.hour == target_hour and now.minute >= target_minute and now.minute < target_minute + 5:
                await emit_daily_digest_snapshot(ctx)
        except asyncio.CancelledError:
            raise
        except (RedisError, TelegramAPIError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("digest_scheduler_error", error=str(exc))
        await asyncio.sleep(30.0)
