"""Global command handler implementations for the aiogram 3 router."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from redis.exceptions import RedisError

from telegram_gw.confirm import create_confirm_challenge
from telegram_gw.emergency import execute_resume
from telegram_gw.ratelimit import check_rate_limit
from telegram_gw.templates import (
    escape_md_v2,
    format_confirm_prompt,
    format_help_message,
    format_orders_message,
    format_pnl_message,
    format_positions_message,
    format_status_message,
    send_or_edit_md_v2,
)
from telegram_gw.venue import CANONICAL_VENUES, VENUE_TO_SOURCE, VenueId, parse_venue_token


def build_confirm_keyboard(action: str, label: str, nonce12: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"Yes, {label}", callback_data=f"c:{action}:{nonce12}"),
                InlineKeyboardButton(text="Cancel", callback_data=f"c:x:{nonce12}"),
            ]
        ]
    )


async def enforce_rate_limit(message: Message, ctx: Any) -> bool:
    """Return True if request is allowed; sends one warning on limit+1 and drops further."""
    if not message.from_user:
        return False
    decision = await check_rate_limit(ctx.redis, message.from_user.id)
    if decision == "allow":
        return True
    if decision == "warn_once":
        await send_or_edit_md_v2(
            ctx.bot,
            chat_id=message.chat.id,
            text=escape_md_v2("Slow down: rate limit is 5 commands per 60s."),
        )
    return False


async def handle_help(message: Message, ctx: Any) -> None:
    if not await enforce_rate_limit(message, ctx):
        return
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_help_message(),
    )


async def _safe_ping(redis: Any) -> bool:
    try:
        return bool(await redis.ping())
    except (RedisError, OSError, TimeoutError, RuntimeError):
        return False


async def _safe_mget(redis: Any, keys: list[str]) -> list[str | None]:
    try:
        return list(await redis.mget(keys))
    except (RedisError, OSError, TimeoutError, RuntimeError):
        return [None] * len(keys)


def _age_seconds(raw_ts: str | None, now_ms: int) -> int | None:
    if not raw_ts:
        return None
    try:
        ts_val = int(float(raw_ts))
    except (TypeError, ValueError):
        return None
    if ts_val < 10_000_000_000:
        ts_val *= 1000
    return max(0, (now_ms - ts_val) // 1000)


async def handle_status(message: Message, ctx: Any) -> None:
    if not await enforce_rate_limit(message, ctx):
        return

    ingest_keys = [f"ops:ingest:heartbeat:{VENUE_TO_SOURCE[v]}" for v in CANONICAL_VENUES]
    (
        exec_health,
        exec_kills,
        engine_health,
        engine_lanes,
        redis_ok,
        ops_vals,
        ingest_vals,
    ) = await asyncio.gather(
        ctx.executors.fanout(ctx.executors.get_health),
        ctx.executors.fanout(ctx.executors.get_kill_switch),
        ctx.engine.get_health(),
        ctx.engine.get_lanes(),
        _safe_ping(ctx.redis),
        _safe_mget(
            ctx.redis,
            ["ops:engine:heartbeat", "ops:engine:paused", "ops:kill:global"],
        ),
        _safe_mget(ctx.redis, ingest_keys),
        return_exceptions=True,
    )

    now_ms = int(time.time() * 1000)
    if isinstance(ops_vals, BaseException):
        ops_vals = [None, None, None]
    if isinstance(ingest_vals, BaseException):
        ingest_vals = [None] * len(CANONICAL_VENUES)
    if isinstance(redis_ok, BaseException):
        redis_ok = False
    if isinstance(exec_health, BaseException):
        exec_health = {}
    if isinstance(exec_kills, BaseException):
        exec_kills = {}

    hb_raw, paused_raw, kill_raw = ops_vals[0], ops_vals[1], ops_vals[2]
    ingest_ages: dict[VenueId, int | None] = {
        v: _age_seconds(ingest_vals[idx], now_ms)
        for idx, v in enumerate(CANONICAL_VENUES)
    }

    lease_held = bool(getattr(ctx.lease, "is_held", False))
    text = format_status_message(
        engine_health=engine_health,
        engine_lanes=engine_lanes,
        redis_ok=bool(redis_ok),
        leader_held=lease_held,
        engine_hb_age_s=_age_seconds(hb_raw, now_ms),
        paused_flag=(str(paused_raw or "") == "1"),
        global_kill_flag=(str(kill_raw or "") == "1"),
        exec_health=exec_health,
        exec_kills=exec_kills,
        ingest_hb_ages_s=ingest_ages,
    )
    await send_or_edit_md_v2(ctx.bot, chat_id=message.chat.id, text=text)


async def handle_positions(message: Message, ctx: Any) -> None:
    if not await enforce_rate_limit(message, ctx):
        return
    positions = await ctx.executors.fanout(ctx.executors.get_positions)
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_positions_message(positions),
    )


async def handle_orders(message: Message, ctx: Any) -> None:
    if not await enforce_rate_limit(message, ctx):
        return
    orders = await ctx.executors.fanout(ctx.executors.get_orders)
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_orders_message(orders),
    )


async def handle_pnl(message: Message, ctx: Any) -> None:
    if not await enforce_rate_limit(message, ctx):
        return
    accounts = await ctx.executors.fanout(ctx.executors.get_account)
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_pnl_message(accounts),
    )


async def handle_pause(message: Message, ctx: Any) -> None:
    if not message.from_user or not await enforce_rate_limit(message, ctx):
        return
    challenge = await create_confirm_challenge(
        ctx.redis,
        kind="p",
        user_id=message.from_user.id,
        chat_id=message.chat.id,
    )
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_confirm_prompt("p"),
        reply_markup=build_confirm_keyboard("p", "PAUSE", challenge.nonce12),
    )


async def handle_resume(message: Message, ctx: Any) -> None:
    if not message.from_user or not await enforce_rate_limit(message, ctx):
        return
    text = await execute_resume(
        ctx,
        user_id=message.from_user.id,
        chat_id=message.chat.id,
    )
    await send_or_edit_md_v2(ctx.bot, chat_id=message.chat.id, text=text)


async def handle_kill(message: Message, ctx: Any) -> None:
    if not message.from_user or not await enforce_rate_limit(message, ctx):
        return
    challenge = await create_confirm_challenge(
        ctx.redis,
        kind="k",
        user_id=message.from_user.id,
        chat_id=message.chat.id,
    )
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_confirm_prompt("k"),
        reply_markup=build_confirm_keyboard("k", "KILL", challenge.nonce12),
    )


async def handle_kill_venue(message: Message, ctx: Any) -> None:
    if not message.from_user or not message.text or not await enforce_rate_limit(message, ctx):
        return
    parts = message.text.strip().split(maxsplit=1)
    venue = parse_venue_token(parts[1] if len(parts) > 1 else None)
    if venue is None:
        await send_or_edit_md_v2(
            ctx.bot,
            chat_id=message.chat.id,
            text=escape_md_v2(
                "Usage: /kill_venue <venue>\n"
                "venues: alpaca_paper | binance_testnet | bybit_testnet | okx_demo\n"
                "aliases: alpaca | binance | bybit | okx"
            ),
        )
        return
    challenge = await create_confirm_challenge(
        ctx.redis,
        kind="v",
        user_id=message.from_user.id,
        chat_id=message.chat.id,
        venue=venue,
    )
    await send_or_edit_md_v2(
        ctx.bot,
        chat_id=message.chat.id,
        text=format_confirm_prompt("v", venue=venue),
        reply_markup=build_confirm_keyboard("v", "KILL VENUE", challenge.nonce12),
    )
