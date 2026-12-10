"""aiogram 3.x Router wiring global commands, `/<venue>-*` inspect, and callbacks."""

from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from telegram_gw.commands import (
    enforce_rate_limit,
    handle_help,
    handle_kill,
    handle_kill_venue,
    handle_orders,
    handle_pause,
    handle_pnl,
    handle_positions,
    handle_resume,
    handle_status,
)
from telegram_gw.confirm import consume_confirm_challenge
from telegram_gw.emergency import execute_global_kill, execute_pause, execute_venue_kill
from telegram_gw.inspect import format_single_venue_inspect
from telegram_gw.ratelimit import check_rate_limit
from telegram_gw.templates import escape_md_v2, send_or_edit_md_v2
from telegram_gw.venue import PREFIXED_CMD_RE, parse_prefixed_command, parse_venue_token


def build_router() -> Router:
    """Build and return the primary aiogram 3 Router for BaturTrade ops."""
    router = Router(name="batur_ops")

    @router.message(Command("help", "start", "venues"))
    async def cmd_help(message: Message, ctx: Any) -> None:
        await handle_help(message, ctx)

    @router.message(Command("status"))
    async def cmd_status(message: Message, ctx: Any) -> None:
        await handle_status(message, ctx)

    @router.message(Command("positions"))
    async def cmd_positions(message: Message, ctx: Any) -> None:
        await handle_positions(message, ctx)

    @router.message(Command("orders"))
    async def cmd_orders(message: Message, ctx: Any) -> None:
        await handle_orders(message, ctx)

    @router.message(Command("pnl"))
    async def cmd_pnl(message: Message, ctx: Any) -> None:
        await handle_pnl(message, ctx)

    @router.message(Command("pause"))
    async def cmd_pause(message: Message, ctx: Any) -> None:
        await handle_pause(message, ctx)

    @router.message(Command("resume"))
    async def cmd_resume(message: Message, ctx: Any) -> None:
        await handle_resume(message, ctx)

    @router.message(Command("kill"))
    async def cmd_kill(message: Message, ctx: Any) -> None:
        await handle_kill(message, ctx)

    @router.message(Command("kill_venue"))
    async def cmd_kill_venue(message: Message, ctx: Any) -> None:
        await handle_kill_venue(message, ctx)

    @router.message(F.text.regexp(PREFIXED_CMD_RE))
    async def cmd_venue_prefixed(message: Message, ctx: Any) -> None:
        if not message.text or not await enforce_rate_limit(message, ctx):
            return
        parsed = parse_prefixed_command(message.text)
        if not parsed:
            return
        raw_venue, noun = parsed
        venue = parse_venue_token(raw_venue)
        if venue is None:
            await send_or_edit_md_v2(
                ctx.bot,
                chat_id=message.chat.id,
                text=escape_md_v2(
                    f"Unknown venue '{raw_venue}'. Allowed: alpaca_paper (alpaca), "
                    "binance_testnet (binance), bybit_testnet (bybit), okx_demo (okx)."
                ),
            )
            return
        text = await format_single_venue_inspect(ctx, venue=venue, noun=noun)
        await send_or_edit_md_v2(ctx.bot, chat_id=message.chat.id, text=text)

    @router.callback_query(F.data.startswith("c:"))
    async def on_confirm_callback(callback: CallbackQuery, ctx: Any) -> None:
        if not callback.data or not callback.message:
            return
        parts = callback.data.split(":", 2)
        if len(parts) != 3:
            await callback.answer("Invalid confirmation payload.", show_alert=True)
            return
        _, action, nonce12 = parts

        rl = await check_rate_limit(ctx.redis, callback.from_user.id)
        if rl == "drop":
            return
        if rl == "warn_once":
            await callback.answer("Slow down: rate limit is 5 commands per 60s.", show_alert=True)
            return

        status_code, challenge = await consume_confirm_challenge(
            ctx.redis, nonce12=nonce12, clicking_user_id=callback.from_user.id
        )
        if status_code == "wrong_user":
            await callback.answer(
                "Only the operator who requested this action may confirm.", show_alert=True
            )
            return
        if status_code == "expired" or challenge is None:
            await callback.answer("Confirmation expired or already used.", show_alert=True)
            return

        if action == "x":
            await callback.answer("Cancelled")
            await send_or_edit_md_v2(
                ctx.bot,
                chat_id=callback.message.chat.id,
                message_id=callback.message.message_id,
                text="Cancelled\\.",
            )
            return

        await callback.answer("Executing...")
        if challenge.kind == "k":
            ctx.spawn(execute_global_kill(ctx, challenge, callback.message.message_id))
        elif challenge.kind == "v":
            ctx.spawn(execute_venue_kill(ctx, challenge, callback.message.message_id))
        elif challenge.kind == "p":
            ctx.spawn(execute_pause(ctx, challenge, callback.message.message_id))

    return router
