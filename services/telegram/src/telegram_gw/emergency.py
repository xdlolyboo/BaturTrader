"""Emergency control workflows: global /kill, single-book /kill_venue, /pause, /resume."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable
from decimal import Decimal
from typing import Any

import httpx
import structlog
from pydantic import ValidationError
from redis.exceptions import RedisError

from common.bus import publish_envelope
from common.contracts import (
    CommandTarget,
    EmergencyCommand,
    EmergencyCommandEvent,
    NotificationEvent,
    NotificationKind,
    NotificationSeverity,
)
from telegram_gw.confirm import ConfirmChallenge
from telegram_gw.dedup import mark_recent_operator_command
from telegram_gw.models import (
    AdminKillRequest,
    AdminKillResponse,
    AdminKillSwitchResponse,
    EngineHealthResponse,
)
from telegram_gw.templates import (
    PAPER_BANNER_ALL,
    escape_md_v2,
    format_global_kill_result,
    format_venue_kill_result,
    md_bold,
    send_or_edit_md_v2,
)
from telegram_gw.venue import CANONICAL_VENUES, VenueId

log = structlog.get_logger(__name__)

_XADD_BACKOFF_S = (0.05, 0.2, 1.0, 2.0, 5.0)


async def _publish_emergency_with_retry(ctx: Any, event: EmergencyCommandEvent) -> bool:
    for delay in (0.0, *_XADD_BACKOFF_S):
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            await publish_envelope(
                ctx.redis,
                stream="control.emergency",
                model=event,
                event_id=event.event_id,
            )
            return True
        except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
            log.error("emergency_xadd_retry_failed", error=str(exc), event_id=event.event_id)
    return False


async def execute_global_kill(
    ctx: Any,
    challenge: ConfirmChallenge,
    message_id: int,
    *,
    poll_timeout_s: float = 15.0,
    poll_interval_s: float = 1.5,
) -> None:
    """Execute global /kill across all 4 venues + control.emergency XADD + position check."""
    req = AdminKillRequest(
        reason="telegram_operator",
        requested_by_user_id=str(challenge.user_id),
        event_id=challenge.event_id,
        scope="global",
    )

    # 1. 4-venue HTTPS fan-out in parallel with shared event_id
    kill_results: dict[VenueId, AdminKillResponse | BaseException] = await ctx.executors.fanout(
        lambda v: ctx.executors.post_kill(v, req)
    )

    # 2. Always publish KILL on control.emergency with venue=""
    emerg_event = EmergencyCommandEvent(
        event_id=challenge.event_id,
        timestamp_ms=int(time.time() * 1000),
        command=EmergencyCommand.KILL,
        target=CommandTarget.BOTH,
        requested_by_user_id=str(challenge.user_id),
        chat_id=str(challenge.chat_id),
        venue="",
    )
    bus_ok = await _publish_emergency_with_retry(ctx, emerg_event)

    # 3. Set Redis mirror flags & emit COMMAND_ACK
    try:
        await ctx.redis.mset({"ops:engine:paused": "1", "ops:kill:global": "1"})
        await mark_recent_operator_command(ctx.redis, "KILL")
        ack = NotificationEvent(
            event_id=challenge.event_id,
            timestamp_ms=int(time.time() * 1000),
            kind=NotificationKind.COMMAND_ACK,
            severity=NotificationSeverity.CRITICAL,
            title="Operator global KILL executed",
            body="Global /kill dispatched to all 4 paper books",
            venue="",
            payload_json=json.dumps({"source": "telegram", "command": "KILL"}),
        )
        await publish_envelope(
            ctx.redis, stream="notifications.outbound", model=ack, event_id=ack.event_id
        )
    except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        log.error("global_kill_redis_mirror_failed", error=str(exc))

    # 4. Poll GET /admin/positions up to poll_timeout_s for open positions to reach 0
    leftovers: dict[VenueId, list[str] | str] = {}
    deadline = time.monotonic() + poll_timeout_s
    while True:
        pos_map = await ctx.executors.fanout(ctx.executors.get_positions)
        all_flat = True
        for v in CANONICAL_VENUES:
            res = pos_map[v]
            if isinstance(res, BaseException):
                leftovers[v] = "positions unknown (HTTP error)"
                all_flat = False
            else:
                non_zero = [f"{p.symbol} {p.qty}" for p in res.positions if p.qty != Decimal(0)]
                leftovers[v] = non_zero
                if non_zero:
                    all_flat = False
        if all_flat or time.monotonic() >= deadline:
            break
        await asyncio.sleep(poll_interval_s)

    # 5. Edit confirmation message with per-venue flatten_client_order_ids
    text = format_global_kill_result(kill_results, leftovers, bus_ok=bus_ok)
    await send_or_edit_md_v2(
        ctx.bot, chat_id=challenge.chat_id, message_id=message_id, text=text
    )


async def execute_venue_kill(
    ctx: Any,
    challenge: ConfirmChallenge,
    message_id: int,
    *,
    poll_timeout_s: float = 15.0,
    poll_interval_s: float = 1.5,
) -> None:
    """Execute single-book /kill_venue: HTTP POST /admin/kill (scope='venue') ONLY."""
    venue: VenueId = challenge.venue  # type: ignore[assignment]
    req = AdminKillRequest(
        reason="telegram_operator_venue",
        requested_by_user_id=str(challenge.user_id),
        event_id=challenge.event_id,
        scope="venue",
    )

    try:
        kill_resp: AdminKillResponse | BaseException = await ctx.executors.post_kill(venue, req)
    except (httpx.HTTPError, ValidationError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        kill_resp = exc

    leftover: list[str] | str = "positions unknown"
    deadline = time.monotonic() + poll_timeout_s
    while True:
        try:
            pos_resp = await ctx.executors.get_positions(venue)
            non_zero = [f"{p.symbol} {p.qty}" for p in pos_resp.positions if p.qty != Decimal(0)]
            leftover = non_zero
            if not non_zero:
                break
        except (httpx.HTTPError, ValidationError, OSError, TimeoutError, RuntimeError, ValueError):
            leftover = "positions unknown (HTTP error)"
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(poll_interval_s)

    text = format_venue_kill_result(venue, kill_resp, leftover)
    await send_or_edit_md_v2(
        ctx.bot, chat_id=challenge.chat_id, message_id=message_id, text=text
    )


async def execute_pause(
    ctx: Any,
    challenge: ConfirmChallenge,
    message_id: int,
) -> None:
    """Publish global PAUSE on control.emergency (venue='') and set ops:engine:paused=1."""
    event = EmergencyCommandEvent(
        event_id=challenge.event_id,
        timestamp_ms=int(time.time() * 1000),
        command=EmergencyCommand.PAUSE,
        target=CommandTarget.ENGINE,
        requested_by_user_id=str(challenge.user_id),
        chat_id=str(challenge.chat_id),
        venue="",
    )
    bus_ok = await _publish_emergency_with_retry(ctx, event)

    try:
        await ctx.redis.set("ops:engine:paused", "1")
        await mark_recent_operator_command(ctx.redis, "PAUSE")
        ack = NotificationEvent(
            event_id=challenge.event_id,
            timestamp_ms=int(time.time() * 1000),
            kind=NotificationKind.COMMAND_ACK,
            severity=NotificationSeverity.WARN,
            title="Operator PAUSE executed",
            body="New signals paused on all four books.",
            venue="",
            payload_json=json.dumps({"source": "telegram", "command": "PAUSE"}),
        )
        await publish_envelope(
            ctx.redis, stream="notifications.outbound", model=ack, event_id=ack.event_id
        )
    except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        log.error("pause_redis_mirror_failed", error=str(exc))

    lines = [
        md_bold(PAPER_BANNER_ALL),
        escape_md_v2("New signals paused on all four books. Open orders unchanged."),
    ]
    if not bus_ok:
        lines.append(escape_md_v2("⚠️ Warning: control.emergency Redis XADD failed!"))
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=challenge.chat_id,
        message_id=message_id,
        text="\n".join(lines),
    )


async def execute_resume(
    ctx: Any,
    *,
    user_id: int,
    chat_id: int,
) -> str:
    """Resume trading if global kill is not armed; report any individually armed venues."""
    global_kill_raw = await ctx.redis.get("ops:kill:global")
    global_killed = str(global_kill_raw or "") == "1"

    engine_coro: Awaitable[EngineHealthResponse] = ctx.engine.get_health()
    ks_coro: Awaitable[dict[VenueId, AdminKillSwitchResponse | BaseException]] = (
        ctx.executors.fanout(ctx.executors.get_kill_switch)
    )
    engine_health_res, kill_switches = await asyncio.gather(
        engine_coro,
        ks_coro,
        return_exceptions=True,
    )

    if isinstance(engine_health_res, EngineHealthResponse) and engine_health_res.killed:
        global_killed = True

    armed_venues: list[VenueId] = []
    if isinstance(kill_switches, dict):
        for v in CANONICAL_VENUES:
            ks = kill_switches.get(v)
            if isinstance(ks, AdminKillSwitchResponse):
                if ks.global_armed:
                    global_killed = True
                if ks.armed or ks.venue_armed:
                    armed_venues.append(v)
        if len(armed_venues) == len(CANONICAL_VENUES):
            global_killed = True

    if global_killed:
        return "\n".join(
            [
                md_bold(PAPER_BANNER_ALL),
                md_bold("⚠️ Global kill switch is ARMED — RESUME blocked"),
                escape_md_v2(
                    "Reset is not available via Telegram. Reset each executor via "
                    "POST /admin/kill-switch/reset before resuming."
                ),
            ]
        )

    event_id = str(uuid.uuid4())
    event = EmergencyCommandEvent(
        event_id=event_id,
        timestamp_ms=int(time.time() * 1000),
        command=EmergencyCommand.RESUME,
        target=CommandTarget.BOTH,
        requested_by_user_id=str(user_id),
        chat_id=str(chat_id),
        venue="",
    )
    bus_ok = await _publish_emergency_with_retry(ctx, event)

    try:
        await ctx.redis.set("ops:engine:paused", "0")
        await mark_recent_operator_command(ctx.redis, "RESUME")
    except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        log.error("resume_redis_mirror_failed", error=str(exc))

    lines = [
        md_bold(PAPER_BANNER_ALL),
        escape_md_v2("Trading resumed (PAUSE cleared)." if bus_ok else "⚠️ control.emergency XADD failed."),
    ]
    if armed_venues:
        lines.append(
            escape_md_v2(
                f"Still armed (venue kill): {', '.join(armed_venues)} — reset via executor admin API"
            )
        )
    return "\n".join(lines)
