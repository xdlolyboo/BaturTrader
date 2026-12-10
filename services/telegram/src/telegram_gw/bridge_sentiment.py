"""Optional `cg-ops` bridge consumer on `sentiment.scores` (Phase 5)."""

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
from common.contracts import SentimentScoreEvent
from pydantic import ValidationError
from redis.exceptions import RedisError

from telegram_gw.dedup import claim_notification_event
from telegram_gw.templates import format_sentiment_alert, send_or_edit_md_v2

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


async def process_sentiment_event(ctx: Any, event: SentimentScoreEvent) -> bool:
    """Alert on verified high-impact sentiment spikes (|raw_score| >= 0.70, urgency >= 0.50)."""
    if not event.llm_verified:
        return False
    if abs(event.raw_score) < 0.70 or event.urgency_weight < 0.50:
        return False
    if not await claim_notification_event(ctx.redis, event.event_id):
        return False

    text = format_sentiment_alert(event)
    await _send_with_retry_after(ctx, text)
    return True


async def run_sentiment_bridge_consumer(ctx: Any) -> None:
    """Consume `sentiment.scores` under `cg-ops` when `TELEGRAM_BRIDGE_SENTIMENT=true`."""
    stream = "sentiment.scores"
    group = "cg-ops"
    await ensure_consumer_group(ctx.redis, stream=stream, group=group, start_id="$")
    consumer_name = f"telegram-sent-{ctx.lease.instance_id[:8]}"

    pending = await xautoclaim_envelopes(
        ctx.redis,
        stream=stream,
        group=group,
        consumer=consumer_name,
        model_cls=SentimentScoreEvent,
        min_idle_time_ms=30000,
        count=20,
    )
    for msg_id, event in pending:
        try:
            await process_sentiment_event(ctx, event)
            await ack_envelopes(ctx.redis, stream, group, msg_id)
        except (RedisError, TelegramAPIError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("sentiment_bridge_pending_error", msg_id=msg_id, error=str(exc))

    while ctx.lease.is_held:
        try:
            entries = await read_group_envelopes(
                ctx.redis,
                stream=stream,
                group=group,
                consumer=consumer_name,
                model_cls=SentimentScoreEvent,
                count=20,
                block_ms=2000,
            )
        except asyncio.CancelledError:
            raise
        except (RedisError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
            log.error("sentiment_bridge_xreadgroup_error", error=str(exc))
            await asyncio.sleep(1.0)
            continue

        for msg_id, event in entries:
            try:
                await process_sentiment_event(ctx, event)
                await ack_envelopes(ctx.redis, stream, group, msg_id)
            except asyncio.CancelledError:
                raise
            except (RedisError, TelegramAPIError, ValidationError, ValueError, TypeError, OSError, TimeoutError, RuntimeError) as exc:
                log.error("sentiment_bridge_dispatch_error", msg_id=msg_id, error=str(exc))
