"""Optional `cg-ops` bridge consumer on `orders.reports` with Redis fill deduplication."""

from __future__ import annotations

import asyncio
import random
from typing import Any

import structlog
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from common.bus import (
    ack_envelopes,
    ensure_consumer_group,
    read_group_envelopes,
    xautoclaim_envelopes,
)
from common.contracts import ExecutionReportEvent, OrderStatus
from pydantic import ValidationError
from redis.exceptions import RedisError

from telegram_gw.dedup import claim_fill_alert, claim_notification_event
from telegram_gw.templates import format_execution_report_fill, send_or_edit_md_v2

log = structlog.get_logger(__name__)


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


async def process_execution_report(ctx: Any, report: ExecutionReportEvent) -> bool:
    """Process an ExecutionReportEvent from `orders.reports`, deduping fills with `alerts.py`."""
    if report.status == OrderStatus.FILLED:
        status_token = "FILLED"
        if not await claim_fill_alert(
            ctx.redis,
            report.venue,
            report.client_order_id,
            report.exec_id,
            status_token,
        ):
            return False
    elif report.status == OrderStatus.PARTIALLY_FILLED:
        if not ctx.settings.telegram_alert_partials:
            return False
        status_token = "PARTIALLY_FILLED"
        if not await claim_fill_alert(
            ctx.redis,
            report.venue,
            report.client_order_id,
            report.exec_id,
            status_token,
        ):
            return False
    elif report.status == OrderStatus.REJECTED:
        if not await claim_notification_event(ctx.redis, report.event_id):
            return False
    else:
        return False

    text = format_execution_report_fill(report)
    await _send_with_retry_after(ctx, text)
    return True


async def run_reports_bridge_consumer(ctx: Any) -> None:
    """Consume `orders.reports` under `cg-ops` when `TELEGRAM_BRIDGE_REPORTS=true`."""
    stream = "orders.reports"
    group = "cg-ops"
    await ensure_consumer_group(ctx.redis, stream=stream, group=group, start_id="$")
    consumer_name = f"telegram-ops-{ctx.lease.instance_id[:8]}"

    pending = await xautoclaim_envelopes(
        ctx.redis,
        stream=stream,
        group=group,
        consumer=consumer_name,
        model_cls=ExecutionReportEvent,
        min_idle_time_ms=30000,
        count=20,
    )
    for msg_id, report in pending:
        try:
            await process_execution_report(ctx, report)
            await ack_envelopes(ctx.redis, stream, group, msg_id)
        except (RedisError, TelegramAPIError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("reports_bridge_pending_error", msg_id=msg_id, error=str(exc))

    while ctx.lease.is_held:
        try:
            entries = await read_group_envelopes(
                ctx.redis,
                stream=stream,
                group=group,
                consumer=consumer_name,
                model_cls=ExecutionReportEvent,
                count=20,
                block_ms=2000,
            )
        except asyncio.CancelledError:
            raise
        except (RedisError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("reports_bridge_xreadgroup_error", error=str(exc))
            await asyncio.sleep(1.0)
            continue

        for msg_id, report in entries:
            try:
                await process_execution_report(ctx, report)
                await ack_envelopes(ctx.redis, stream, group, msg_id)
            except asyncio.CancelledError:
                raise
            except (RedisError, TelegramAPIError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
                log.error("reports_bridge_dispatch_error", msg_id=msg_id, error=str(exc))
