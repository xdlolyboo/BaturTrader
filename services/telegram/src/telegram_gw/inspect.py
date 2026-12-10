"""Single-venue read-only inspect handlers for `/<venue>-*` commands."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any

import httpx
from pydantic import ValidationError

from telegram_gw.models import AdminHealthResponse, AdminKillSwitchResponse
from telegram_gw.templates import (
    escape_md_v2,
    format_venue_actions,
    format_venue_assets,
    format_venue_orders,
    format_venue_pnl,
    format_venue_positions,
    format_venue_status,
)
from telegram_gw.venue import VenueId


async def format_single_venue_inspect(
    ctx: Any,
    *,
    venue: VenueId,
    noun: str,
) -> str:
    """Query ONLY the requested venue's executor GET endpoint and render MarkdownV2."""
    norm_noun = noun.strip().lower().replace("_", "-")
    try:
        if norm_noun == "assets":
            return format_venue_assets(await ctx.executors.get_assets(venue))
        if norm_noun == "positions":
            return format_venue_positions(await ctx.executors.get_positions(venue))
        if norm_noun == "orders":
            return format_venue_orders(await ctx.executors.get_orders(venue))
        if norm_noun == "pnl":
            return format_venue_pnl(await ctx.executors.get_account(venue))
        if norm_noun == "last-10-actions":
            return format_venue_actions(await ctx.executors.get_actions(venue, limit=10))
        if norm_noun == "status":
            health_coro: Awaitable[AdminHealthResponse] = ctx.executors.get_health(venue)
            ks_coro: Awaitable[AdminKillSwitchResponse] = ctx.executors.get_kill_switch(venue)
            health, kill_switch = await asyncio.gather(
                health_coro,
                ks_coro,
                return_exceptions=True,
            )
            return format_venue_status(venue, health, kill_switch)
    except (httpx.HTTPError, ValidationError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        return escape_md_v2(f"{venue} ({norm_noun}): error ({type(exc).__name__})")

    return escape_md_v2(
        "Unknown inspect noun. Use: assets, positions, orders, pnl, last-10-actions, status."
    )
