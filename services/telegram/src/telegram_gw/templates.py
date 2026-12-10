"""MarkdownV2 escaper, mandatory paper banners, message formatters, and plain-text fallback."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup

from common.contracts import (
    ExecutionReportEvent,
    NotificationEvent,
    NotificationKind,
    SentimentScoreEvent,
)
from telegram_gw.models import (
    AdminAccountResponse,
    AdminActionsResponse,
    AdminAssetsResponse,
    AdminHealthResponse,
    AdminKillResponse,
    AdminKillSwitchResponse,
    AdminOrdersResponse,
    AdminPositionsResponse,
    EngineHealthResponse,
    EngineLanesResponse,
)
from telegram_gw.venue import CANONICAL_VENUES, VENUE_QUOTE_CURRENCY, VenueId

_MDV2_RE = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")

PAPER_BANNER_ALL = "PAPER · alpaca_paper · binance_testnet · bybit_testnet · okx_demo"

PAPER_BANNER_VENUE: dict[str, str] = {
    "alpaca_paper": "PAPER · alpaca_paper · crypto paper · not live",
    "binance_testnet": "PAPER · binance_testnet · spot testnet · not live",
    "bybit_testnet": "PAPER · bybit_testnet · spot testnet · not live",
    "okx_demo": "PAPER · okx_demo · demo cash · not live",
    "unknown": "PAPER · venue unknown · not live",
}

VENUE_DISPLAY_NAME: dict[str, str] = {
    "alpaca_paper": "Alpaca",
    "binance_testnet": "Binance",
    "bybit_testnet": "Bybit",
    "okx_demo": "OKX",
}


def escape_md_v2(value: object) -> str:
    """Escape any string, Decimal, or number for Telegram MarkdownV2 body text."""
    return _MDV2_RE.sub(r"\\\1", str(value))


def md_bold(value: object) -> str:
    return f"*{escape_md_v2(value)}*"


def md_code(value: object) -> str:
    escaped = str(value).replace("\\", "\\\\").replace("`", "\\`")
    return f"`{escaped}`"


def paper_banner_venue(venue: str) -> str:
    return PAPER_BANNER_VENUE.get(venue, PAPER_BANNER_VENUE["unknown"])


def venue_display_name(venue: str) -> str:
    return VENUE_DISPLAY_NAME.get(venue, venue)


def _parse_decimal(raw: object) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, Decimal):
        return raw if raw.is_finite() else None
    text = str(raw).strip()
    if not text or text.lower() in {"n/a", "none", "null", "nan", "-"}:
        return None
    try:
        parsed = Decimal(text)
        return parsed if parsed.is_finite() else None
    except InvalidOperation:
        return None


def _fmt_dec(val: object, places: int = 2) -> str:
    parsed = _parse_decimal(val)
    if parsed is None:
        return "n/a"
    return f"{parsed:.{places}f}"


def _fmt_money(
    raw: object,
    quote: str = "",
    *,
    signed: bool = False,
    places: int = 2,
) -> str:
    """Format a monetary amount with thousands separators and 2 decimals (never 18 zeros)."""
    parsed = _parse_decimal(raw)
    if parsed is None:
        return "n/a"
    if parsed == Decimal(0):
        parsed = Decimal(0)
    sign = "-" if parsed < 0 else ("+" if signed and parsed > 0 else "")
    num = f"{abs(parsed):,.{places}f}"
    q = quote.strip().upper()
    if q == "USD":
        return f"{sign}${num} USD"
    if q:
        return f"{sign}{num} {q}"
    return f"{sign}{num}"


def _fmt_price(raw: object, quote: str = "") -> str:
    """Format an asset price cleanly based on magnitude."""
    parsed = _parse_decimal(raw)
    if parsed is None:
        return "n/a"
    abs_val = abs(parsed)
    places = 2 if abs_val >= Decimal(100) else (4 if abs_val >= Decimal(1) else 6)
    num = f"{parsed:,.{places}f}"
    if places == 6 and "." in num:
        num = num.rstrip("0").rstrip(".")
    q = quote.strip().upper()
    if q == "USD":
        return f"${num} USD"
    if q:
        return f"{num} {q}"
    return num


def _fmt_qty(val: object) -> str:
    """Format an asset quantity without trailing zeros."""
    parsed = _parse_decimal(val)
    if parsed is None:
        return "n/a"
    if parsed == Decimal(0):
        return "0"
    quantized = parsed.quantize(Decimal("0.00000001")) if abs(parsed) < Decimal(1) else parsed.quantize(Decimal("0.000001"))
    text = format(quantized.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


def _fmt_short_ts(ts: datetime | str) -> str:
    """Shorten ISO-8601 UTC timestamp or datetime to `HH:MM:SS UTC` for compact mobile readability."""
    if isinstance(ts, datetime):
        return ts.strftime("%H:%M:%S UTC")
    text = ts.strip()
    if "T" in text and len(text) >= 19:
        return text[11:19] + " UTC"
    return text


async def send_or_edit_md_v2(
    bot: Bot,
    *,
    chat_id: int,
    text: str,
    message_id: int | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Send or edit a MarkdownV2 message; fall back once to plain text on entity parse errors."""
    try:
        if message_id is not None:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN_V2,
                reply_markup=reply_markup,
            )
        else:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN_V2,
                reply_markup=reply_markup,
            )
    except TelegramBadRequest as exc:
        if "can't parse entities" not in str(exc).lower():
            raise
        plain = text.replace("\\", "")
        if message_id is not None:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=plain,
                parse_mode=None,
                reply_markup=reply_markup,
            )
        else:
            await bot.send_message(
                chat_id=chat_id,
                text=plain,
                parse_mode=None,
                reply_markup=reply_markup,
            )


def format_help_message() -> str:
    lines = [
        md_bold("🤖 BaturTrade Bot Commands"),
        md_code(PAPER_BANNER_ALL),
        "",
        md_bold("Overview"),
        escape_md_v2("• /status — Health of engine, Redis & 4 exchanges"),
        escape_md_v2("• /pnl — Balances & 1d / 7d PnL (USD & USDT separate)"),
        escape_md_v2("• /positions — Open positions across all 4 books"),
        escape_md_v2("• /orders — Open orders across all 4 books"),
        "",
        md_bold("Safety Controls (2-step confirm)"),
        escape_md_v2("• /pause — Pause new orders on all 4 exchanges"),
        escape_md_v2("• /resume — Resume trading"),
        escape_md_v2("• /kill — Cancel & flatten ALL 4 paper books"),
        escape_md_v2("• /kill_venue <venue> — Cancel & flatten ONE book"),
        "",
        md_bold("Single-Exchange Inspect (/<venue>-*)"),
        escape_md_v2("• Venues: alpaca | binance | bybit | okx"),
        escape_md_v2("• Commands: status | assets | positions | orders | pnl | last-10-actions"),
        escape_md_v2("• Example: /bybit-pnl, /okx-last-10-actions, /binance-assets"),
    ]
    return "\n".join(lines)


def format_status_message(
    *,
    engine_health: EngineHealthResponse | BaseException | None,
    engine_lanes: EngineLanesResponse | BaseException | None,
    redis_ok: bool,
    leader_held: bool,
    engine_hb_age_s: int | None,
    paused_flag: bool,
    global_kill_flag: bool,
    exec_health: Mapping[VenueId, AdminHealthResponse | BaseException],
    exec_kills: Mapping[VenueId, AdminKillSwitchResponse | BaseException],
    ingest_hb_ages_s: Mapping[VenueId, int | None],
) -> str:
    if isinstance(engine_lanes, EngineLanesResponse):
        effective_paused = paused_flag or engine_lanes.paused
        effective_killed = global_kill_flag or engine_lanes.global_killed
    else:
        effective_paused = paused_flag
        effective_killed = global_kill_flag

    if effective_killed:
        trading_state = "PAPER-KILLED"
        state_icon = "🔴"
    elif effective_paused:
        trading_state = "PAPER-PAUSED"
        state_icon = "🟡"
    else:
        trading_state = "PAPER-ACTIVE"
        state_icon = "🟢"

    lines: list[str] = [
        md_bold(f"{state_icon} System Status"),
        md_code(PAPER_BANNER_ALL),
        "",
        escape_md_v2(f"• Trading: {trading_state}"),
        escape_md_v2(f"• Kill global: {'ARMED' if effective_killed else 'off'}"),
    ]

    if isinstance(engine_health, EngineHealthResponse):
        hb_str = f"hb {engine_hb_age_s}s" if engine_hb_age_s is not None else "hb n/a"
        eng_icon = "🟢" if engine_health.ok else "🟡"
        eng_ok = "ok" if engine_health.ok else "degraded"
        bar_part = (
            f" · last bar {engine_health.last_bar_age_ms // 1000}s"
            if engine_health.last_bar_age_ms is not None
            else ""
        )
        lines.append(escape_md_v2(f"• Engine: {eng_icon} {eng_ok} ({hb_str}{bar_part})"))
    else:
        err_name = type(engine_health).__name__ if isinstance(engine_health, BaseException) else "n/a"
        lines.append(escape_md_v2(f"• Engine: 🔴 unreachable ({err_name})"))

    lease_str = "held" if leader_held else "standby"
    lines.append(
        escape_md_v2(
            f"• Redis: {'🟢 ok' if redis_ok else '🔴 error'} (leader: {lease_str})"
        )
    )
    lines.append("")
    lines.append(md_bold("Exchanges"))

    for venue in CANONICAL_VENUES:
        h = exec_health.get(venue)
        k = exec_kills.get(venue)
        exec_ok = isinstance(h, AdminHealthResponse) and h.status == "ok"
        exec_str = "ok" if exec_ok else "err"
        if isinstance(k, AdminKillSwitchResponse):
            armed = k.armed or k.global_armed
            kill_str = "ARMED" if armed else "off"
        else:
            armed = False
            kill_str = "err"
        dot = "🔴" if (armed or not exec_ok) else "🟢"
        ing_age = ingest_hb_ages_s.get(venue)
        ing_str = f"feed {ing_age}s" if ing_age is not None else "feed n/a"
        lines.append(
            escape_md_v2(
                f"• {dot} {venue_display_name(venue)} ({venue}) — exec {exec_str} · kill {kill_str} · {ing_str}"
            )
        )

    return "\n".join(lines)


def format_positions_message(
    positions_map: Mapping[VenueId, AdminPositionsResponse | BaseException],
) -> str:
    lines: list[str] = [
        md_bold("📌 Open Positions"),
        md_code(PAPER_BANNER_ALL),
        "",
    ]

    usd_upnl = Decimal(0)
    usdt_upnl = Decimal(0)
    usd_books = 0
    usdt_books = 0

    for venue in CANONICAL_VENUES:
        quote = VENUE_QUOTE_CURRENCY[venue]
        res = positions_map.get(venue)
        lines.append(md_bold(f"{venue_display_name(venue)} ({venue} · {quote})"))
        if not isinstance(res, AdminPositionsResponse):
            lines.append(escape_md_v2(f"• unreachable ({type(res).__name__ if res else 'missing'})"))
            lines.append("")
            continue

        if quote == "USD":
            usd_books += 1
        else:
            usdt_books += 1

        open_pos = [p for p in res.positions if p.qty != Decimal(0)]
        if not open_pos:
            lines.append(escape_md_v2("• flat (no open positions)"))
            lines.append("")
            continue

        for pos in open_pos:
            lines.append(
                escape_md_v2(
                    f"• {pos.symbol} {pos.side} · qty {_fmt_qty(pos.qty)} · "
                    f"entry {_fmt_price(pos.avg_entry_price)} · mkt {_fmt_price(pos.market_price)} · "
                    f"uPnL {_fmt_money(pos.unrealized_pnl, quote, signed=True)}"
                )
            )
            if quote == "USD":
                usd_upnl += pos.unrealized_pnl
            else:
                usdt_upnl += pos.unrealized_pnl
        lines.append("")

    lines.append(md_bold("Unrealized PnL Subtotals"))
    lines.append(escape_md_v2(f"• USD Subtotal ({usd_books}/1 books): uPnL {usd_upnl:+.2f} USD"))
    lines.append(escape_md_v2(f"• USDT Subtotal ({usdt_books}/3 books): uPnL {usdt_upnl:+.2f} USDT"))
    return "\n".join(lines)


def format_orders_message(
    orders_map: Mapping[VenueId, AdminOrdersResponse | BaseException],
) -> str:
    lines: list[str] = [
        md_bold("🧾 Open Orders"),
        md_code(PAPER_BANNER_ALL),
        "",
    ]
    for venue in CANONICAL_VENUES:
        quote = VENUE_QUOTE_CURRENCY[venue]
        res = orders_map.get(venue)
        lines.append(md_bold(f"{venue_display_name(venue)} ({venue} · {quote})"))
        if not isinstance(res, AdminOrdersResponse):
            lines.append(escape_md_v2(f"• unreachable ({type(res).__name__ if res else 'missing'})"))
            lines.append("")
            continue
        if not res.orders:
            lines.append(escape_md_v2("• none"))
            lines.append("")
            continue
        for o in res.orders:
            qty_str = (
                _fmt_qty(o.ordered_qty)
                if o.ordered_qty is not None
                else _fmt_money(o.ordered_notional, quote)
            )
            px_str = f" @ {_fmt_price(o.limit_price)}" if o.limit_price is not None else ""
            lines.append(
                escape_md_v2(
                    f"• {o.symbol} {o.side} {o.type}{px_str} [{o.status}] · "
                    f"filled {_fmt_qty(o.filled_qty)}/{qty_str} · "
                )
                + md_code(o.client_order_id)
            )
        lines.append("")
    return "\n".join(lines).rstrip()


def format_pnl_message(
    accounts: Mapping[VenueId, AdminAccountResponse | BaseException],
) -> str:
    reporting = sum(
        1 for v in CANONICAL_VENUES if isinstance(accounts.get(v), AdminAccountResponse)
    )
    lines: list[str] = [
        md_bold("📊 PnL & Account Summary"),
        md_code(PAPER_BANNER_ALL),
        escape_md_v2(f"Reporting: {reporting}/4 exchanges · USD & USDT tracked separately"),
        "",
    ]

    usd_eq = Decimal(0)
    usd_upnl = Decimal(0)
    usd_1d = Decimal(0)
    usd_7d = Decimal(0)
    usd_count = 0

    usdt_eq = Decimal(0)
    usdt_upnl = Decimal(0)
    usdt_1d = Decimal(0)
    usdt_7d = Decimal(0)
    usdt_count = 0

    for venue in CANONICAL_VENUES:
        quote = VENUE_QUOTE_CURRENCY[venue]
        res = accounts.get(venue)
        lines.append(md_bold(f"{venue_display_name(venue)} ({venue} · {quote})"))
        if not isinstance(res, AdminAccountResponse):
            lines.append(escape_md_v2("• unreachable"))
            lines.append("")
            continue

        lines.append(
            escape_md_v2(
                f"• Equity: {_fmt_money(res.equity, quote)} · Cash: {_fmt_money(res.cash, quote)}"
            )
        )
        lines.append(
            escape_md_v2(
                f"• uPnL: {res.unrealized_pnl:+.2f} | "
                f"Today (1d): {res.realized_pnl_today:+.2f} | "
                f"Week (7d): {res.realized_pnl_week:+.2f} {quote}"
            )
        )
        lines.append("")

        if quote == "USD":
            usd_eq += res.equity
            usd_upnl += res.unrealized_pnl
            usd_1d += res.realized_pnl_today
            usd_7d += res.realized_pnl_week
            usd_count += 1
        else:
            usdt_eq += res.equity
            usdt_upnl += res.unrealized_pnl
            usdt_1d += res.realized_pnl_today
            usdt_7d += res.realized_pnl_week
            usdt_count += 1

    lines.append(md_bold("Subtotals by Currency"))
    lines.append(
        escape_md_v2(
            f"• USD Subtotal ({usd_count}/1 books): Equity {usd_eq:.2f} | "
            f"uPnL {usd_upnl:+.2f} | 1d {usd_1d:+.2f} | 7d {usd_7d:+.2f} USD"
        )
    )
    lines.append(
        escape_md_v2(
            f"• USDT Subtotal ({usdt_count}/3 books): Equity {usdt_eq:.2f} | "
            f"uPnL {usdt_upnl:+.2f} | 1d {usdt_1d:+.2f} | 7d {usdt_7d:+.2f} USDT"
        )
    )
    return "\n".join(lines)


def format_venue_assets(resp: AdminAssetsResponse) -> str:
    lines: list[str] = [
        md_bold(f"💰 {venue_display_name(resp.venue)} · Assets ({resp.venue})"),
        md_code(paper_banner_venue(resp.venue)),
        "",
    ]
    if not resp.assets:
        lines.append(escape_md_v2("• none"))
        return "\n".join(lines)
    for item in resp.assets:
        lines.append(
            escape_md_v2(
                f"• {item.asset}: {_fmt_qty(item.total_balance)} "
                f"(avail {_fmt_qty(item.available)} · locked {_fmt_qty(item.locked)})"
            )
        )
    return "\n".join(lines)


def format_venue_positions(resp: AdminPositionsResponse) -> str:
    quote = resp.quote_currency or VENUE_QUOTE_CURRENCY[resp.venue]
    lines: list[str] = [
        md_bold(f"📌 {venue_display_name(resp.venue)} · Positions ({resp.venue})"),
        md_code(paper_banner_venue(resp.venue)),
        "",
    ]
    open_pos = [p for p in resp.positions if p.qty != Decimal(0)]
    if not open_pos:
        lines.append(escape_md_v2("• flat (no open positions)"))
        return "\n".join(lines)
    for pos in open_pos:
        lines.append(
            escape_md_v2(
                f"• {pos.symbol} {pos.side} · qty {_fmt_qty(pos.qty)} · "
                f"entry {_fmt_price(pos.avg_entry_price)} · mkt {_fmt_price(pos.market_price)} · "
                f"uPnL {_fmt_money(pos.unrealized_pnl, quote, signed=True)}"
            )
        )
    return "\n".join(lines)


def format_venue_orders(resp: AdminOrdersResponse) -> str:
    quote = resp.quote_currency or VENUE_QUOTE_CURRENCY[resp.venue]
    lines: list[str] = [
        md_bold(f"🧾 {venue_display_name(resp.venue)} · Open Orders ({resp.venue})"),
        md_code(paper_banner_venue(resp.venue)),
        "",
    ]
    if not resp.orders:
        lines.append(escape_md_v2("• none"))
        return "\n".join(lines)
    for o in resp.orders:
        qty_str = (
            _fmt_qty(o.ordered_qty)
            if o.ordered_qty is not None
            else _fmt_money(o.ordered_notional, quote)
        )
        px_str = f" @ {_fmt_price(o.limit_price)}" if o.limit_price is not None else ""
        lines.append(
            escape_md_v2(
                f"• {o.symbol} {o.side} {o.type}{px_str} [{o.status}] · "
                f"filled {_fmt_qty(o.filled_qty)}/{qty_str} · "
            )
            + md_code(o.client_order_id)
        )
    return "\n".join(lines)


def format_venue_pnl(resp: AdminAccountResponse) -> str:
    quote = resp.currency or VENUE_QUOTE_CURRENCY[resp.venue]
    lines: list[str] = [
        md_bold(f"📊 {venue_display_name(resp.venue)} · PnL & Account ({resp.venue})"),
        md_code(paper_banner_venue(resp.venue)),
        "",
        escape_md_v2(f"• Equity: {_fmt_money(resp.equity, quote)}"),
        escape_md_v2(f"• Cash: {_fmt_money(resp.cash, quote)}"),
        escape_md_v2(f"• Buying power: {_fmt_money(resp.buying_power, quote)}"),
        escape_md_v2(f"• Unrealized PnL: {_fmt_money(resp.unrealized_pnl, quote, signed=True)}"),
        escape_md_v2(f"• Today (1d): {resp.realized_pnl_today:+.2f} {quote}"),
        escape_md_v2(f"• Week (7d): {resp.realized_pnl_week:+.2f} {quote}"),
    ]
    return "\n".join(lines)


def format_venue_actions(resp: AdminActionsResponse) -> str:
    lines: list[str] = [
        md_bold(
            f"⚡ {venue_display_name(resp.venue)} · Last {len(resp.actions)} Actions ({resp.venue})"
        ),
        md_code(paper_banner_venue(resp.venue)),
        "",
    ]
    if not resp.actions:
        lines.append(escape_md_v2("• no recent actions"))
        return "\n".join(lines)
    for item in resp.actions:
        px = f" @ {_fmt_price(item.price)}" if item.price is not None else ""
        reason = f" ({item.reject_reason})" if item.reject_reason else ""
        lines.append(
            escape_md_v2(
                f"• {_fmt_short_ts(item.ts)} · {item.side} {item.symbol} "
                f"{_fmt_qty(item.qty)}{px} [{item.status}]{reason} · "
            )
            + md_code(item.client_order_id)
        )
    return "\n".join(lines)


def format_venue_status(
    venue: VenueId,
    health: AdminHealthResponse | BaseException,
    kill_switch: AdminKillSwitchResponse | BaseException,
) -> str:
    lines: list[str] = [
        md_bold(f"🔎 {venue_display_name(venue)} · Status ({venue})"),
        md_code(paper_banner_venue(venue)),
        "",
    ]
    if isinstance(health, AdminHealthResponse):
        icon = "🟢" if health.status == "ok" else "🟡"
        lines.append(escape_md_v2(f"• Executor health: {icon} {health.status}"))
    else:
        lines.append(
            escape_md_v2(f"• Executor health: 🔴 unreachable ({type(health).__name__})")
        )

    if isinstance(kill_switch, AdminKillSwitchResponse):
        lines.append(
            escape_md_v2(
                f"• Kill switch: {'🔴 ARMED' if kill_switch.armed else 'off'} "
                f"(global: {'ARMED' if kill_switch.global_armed else 'off'})"
            )
        )
        if kill_switch.reason:
            lines.append(escape_md_v2(f"• Reason: {kill_switch.reason}"))
    else:
        lines.append(
            escape_md_v2(f"• Kill switch: 🔴 unreachable ({type(kill_switch).__name__})")
        )
    return "\n".join(lines)


def format_confirm_prompt(kind: str, *, venue: str = "") -> str:
    if kind == "p":
        return "\n".join(
            [
                md_bold("⏸️ Confirm PAUSE?"),
                md_code(PAPER_BANNER_ALL),
                "",
                escape_md_v2(
                    "New OrderRequests will stop on all four books. Open orders stay working."
                ),
            ]
        )
    if kind == "k":
        return "\n".join(
            [
                md_bold("⚠️ Confirm KILL all books?"),
                md_code(PAPER_BANNER_ALL),
                "",
                escape_md_v2(
                    "This cancels open orders and market-sells positions on "
                    "alpaca_paper, binance_testnet, bybit_testnet, and okx_demo "
                    "(paper / testnet / demo only — not live)."
                ),
            ]
        )
    return "\n".join(
        [
            md_bold(f"⚠️ Confirm KILL {venue_display_name(venue)} ({venue})?"),
            md_code(paper_banner_venue(venue)),
            "",
            escape_md_v2(
                f"This flattens the {venue} book only. The other three paper books are not touched."
            ),
        ]
    )


def format_global_kill_result(
    kill_results: Mapping[VenueId, AdminKillResponse | BaseException],
    leftovers: Mapping[VenueId, list[str] | str],
    *,
    bus_ok: bool,
) -> str:
    lines: list[str] = [
        md_bold("⚠️ Operator KILL (all books)"),
        md_code(PAPER_BANNER_ALL),
        "",
    ]
    for venue in CANONICAL_VENUES:
        res = kill_results.get(venue)
        left = leftovers.get(venue, "unknown")
        if isinstance(res, BaseException):
            lines.append(escape_md_v2(f"• {venue}: HTTP error ({type(res).__name__}) — {left}"))
            continue
        if res is None:
            lines.append(escape_md_v2(f"• {venue}: no response — {left}"))
            continue
        left_str = (
            "none"
            if left == []
            else (", ".join(left) if isinstance(left, list) else str(left))
        )
        ids_str = (
            ", ".join(res.flatten_client_order_ids) if res.flatten_client_order_ids else "none"
        )
        lines.append(
            escape_md_v2(
                f"• {venue}: canceled {res.canceled} · flatten {res.flatten_submitted} ({ids_str}) · leftover {left_str}"
            )
        )
        if res.errors:
            lines.append(escape_md_v2(f"  errors: {'; '.join(res.errors)}"))

    lines.append("")
    if not bus_ok:
        lines.append(
            escape_md_v2("⚠️ Warning: control.emergency Redis XADD failed; check engine status!")
        )
    lines.append(
        escape_md_v2("Reset: not via Telegram — use each executor POST /admin/kill-switch/reset")
    )
    return "\n".join(lines)


def format_venue_kill_result(
    venue: VenueId,
    kill_resp: AdminKillResponse | BaseException,
    leftover: list[str] | str,
) -> str:
    lines: list[str] = [
        md_bold(f"⚠️ Operator KILL ({venue} only)"),
        md_code(paper_banner_venue(venue)),
        "",
    ]
    if isinstance(kill_resp, BaseException):
        lines.append(
            escape_md_v2(f"• {venue}: HTTP error ({type(kill_resp).__name__}) — {leftover}")
        )
    else:
        left_str = (
            "none"
            if leftover == []
            else (", ".join(leftover) if isinstance(leftover, list) else str(leftover))
        )
        ids_str = (
            ", ".join(kill_resp.flatten_client_order_ids)
            if kill_resp.flatten_client_order_ids
            else "none"
        )
        lines.append(
            escape_md_v2(
                f"• {venue}: canceled {kill_resp.canceled} · flatten {kill_resp.flatten_submitted} ({ids_str}) · leftover {left_str}"
            )
        )
        if kill_resp.errors:
            lines.append(escape_md_v2(f"  errors: {'; '.join(kill_resp.errors)}"))
    lines.append("")
    lines.append(escape_md_v2("Other three paper books untouched."))
    lines.append(
        escape_md_v2("Reset: not via Telegram — use executor POST /admin/kill-switch/reset")
    )
    return "\n".join(lines)


def format_notification_event(event: NotificationEvent, *, venue: str) -> str:
    """Format a NotificationEvent cleanly for mobile readability."""
    payload = event.payload_dict
    banner = (
        PAPER_BANNER_ALL
        if event.kind in {NotificationKind.SYSTEM, NotificationKind.SENTIMENT} and venue == "unknown"
        else paper_banner_venue(venue)
    )
    quote = cast(Mapping[str, str], VENUE_QUOTE_CURRENCY).get(
        venue, str(payload.get("currency", payload.get("quote_currency", "")))
    )
    display = venue_display_name(venue)

    if event.kind == NotificationKind.FILL:
        side = str(payload.get("side", "")).upper()
        emoji = "🟢" if side != "SELL" else "🔴"
        header = f"{emoji} {side} Filled · {display}" if side else f"🟢 Order Filled · {display}"
        symbol = event.symbol or str(payload.get("symbol", ""))
        fill_px = payload.get("avg_fill_price") or payload.get("price") or payload.get("fill_price") or payload.get("last_price")
        qty = payload.get("filled_qty") or payload.get("last_qty") or payload.get("qty")
        fee = payload.get("fee")
        slip = payload.get("slippage")
        ref_px = payload.get("expected_price") or payload.get("reference_price")
        coid = event.client_order_id or str(payload.get("client_order_id", ""))

        lines = [md_bold(header), md_code(banner), ""]
        if symbol:
            lines.append(escape_md_v2("• Pair: ") + md_code(symbol))
        if fill_px is not None:
            lines.append(escape_md_v2("• Price: ") + md_code(_fmt_price(fill_px, quote)))
        if qty is not None:
            lines.append(escape_md_v2("• Qty: ") + md_code(_fmt_qty(qty)))
        fee_dec = _parse_decimal(fee)
        if fee_dec is not None and fee_dec > Decimal(0):
            lines.append(escape_md_v2("• Fee: ") + md_code(_fmt_qty(fee_dec)))
        if slip is not None and ref_px is not None:
            lines.append(
                escape_md_v2(
                    f"• Slippage: {_fmt_dec(slip, 4)} (ref {_fmt_price(ref_px, quote)})"
                )
            )
        if coid:
            lines.append(escape_md_v2("• Order: ") + md_code(coid))
        return "\n".join(lines)

    if event.kind == NotificationKind.RISK_BREACH:
        reason = str(payload.get("reason", event.title))
        lines = [
            md_bold(f"⚠️ Kill Switch ARMED · {display}"),
            md_code(paper_banner_venue(venue)),
            "",
            escape_md_v2(f"• Reason: {reason}"),
            escape_md_v2(f"• Detail: {event.body}"),
        ]
        if venue in CANONICAL_VENUES:
            lines.append(
                escape_md_v2(
                    f"• Flatten: no (auto daily-loss; use /kill_venue {venue} to flatten)"
                )
            )
        return "\n".join(lines)

    if event.kind == NotificationKind.DAILY_PNL:
        equity = payload.get("equity")
        upnl = payload.get("unrealized_pnl")
        net_1d = payload.get("realized_pnl_today", payload.get("net_pnl"))
        net_7d = payload.get("realized_pnl_week")

        lines = [
            md_bold(f"📊 {display} · Balance & PnL"),
            md_code(paper_banner_venue(venue)),
            "",
            escape_md_v2("• Equity: ") + md_code(_fmt_money(equity, quote)),
            escape_md_v2("• Today (1d): ")
            + md_code(_fmt_money(net_1d, quote, signed=True)),
            escape_md_v2("• Week (7d): ")
            + md_code(_fmt_money(net_7d, quote, signed=True)),
        ]
        upnl_dec = _parse_decimal(upnl)
        if upnl_dec is not None and upnl_dec != Decimal(0):
            lines.append(
                escape_md_v2("• Unrealized: ")
                + md_code(_fmt_money(upnl_dec, quote, signed=True))
            )
        return "\n".join(lines)

    lines = [
        md_bold(f"ℹ️ {event.title}"),
        md_code(banner),
        "",
        escape_md_v2(event.body),
    ]
    if event.symbol:
        lines.append(escape_md_v2("• Pair: ") + md_code(event.symbol))
    if event.client_order_id:
        lines.append(escape_md_v2("• Order: ") + md_code(event.client_order_id))
    return "\n".join(lines)


def format_execution_report_fill(report: ExecutionReportEvent) -> str:
    """Format an ExecutionReportEvent fill/reject alert cleanly."""
    banner = paper_banner_venue(report.venue)
    display = venue_display_name(report.venue)
    quote = VENUE_QUOTE_CURRENCY.get(report.venue, "")
    status_name = report.status.name.removeprefix("ORDER_STATUS_")
    if status_name == "REJECTED":
        lines = [
            md_bold(f"🔴 Order Rejected · {display}"),
            md_code(banner),
            "",
            escape_md_v2("• Pair: ") + md_code(report.symbol),
            escape_md_v2(f"• Reason: {report.reject_reason or 'unknown'}"),
            escape_md_v2("• Order: ") + md_code(report.client_order_id),
        ]
        return "\n".join(lines)

    price = report.avg_fill_price or report.last_fill_price
    qty = report.last_fill_qty or report.filled_qty
    lines = [
        md_bold(f"🟢 Order {status_name.title()} · {display}"),
        md_code(banner),
        "",
        escape_md_v2("• Pair: ") + md_code(report.symbol),
    ]
    if price is not None and price > Decimal(0):
        lines.append(escape_md_v2("• Price: ") + md_code(_fmt_price(price, quote)))
    lines.append(escape_md_v2("• Qty: ") + md_code(_fmt_qty(qty)))
    lines.append(escape_md_v2("• Order: ") + md_code(report.client_order_id))
    return "\n".join(lines)


def format_sentiment_alert(event: SentimentScoreEvent) -> str:
    action_name = event.suggested_action.name.removeprefix("SUGGESTED_ACTION_")
    lines = [
        md_bold("📰 High-Impact Sentiment"),
        md_code(PAPER_BANNER_ALL),
        "",
        escape_md_v2("• Asset: ") + md_code(event.symbol),
        escape_md_v2(
            f"• Polarity: {event.raw_score:+.2f} · Urgency: {event.urgency_weight:.2f}"
        ),
        escape_md_v2(
            f"• Verified: {'yes' if event.llm_verified else 'no'} "
            f"(legitimacy {event.legitimacy_score:.2f})"
        ),
        escape_md_v2(f"• Action: {action_name}"),
    ]
    if event.headline:
        lines.append("")
        lines.append(escape_md_v2(event.headline[:200]))
    return "\n".join(lines)


def format_daily_digest(
    accounts: Mapping[VenueId, AdminAccountResponse | BaseException],
    extra_by_venue: Mapping[VenueId, Mapping[str, Any]] | None = None,
) -> str:
    """Format coalesced 4-venue daily digest (never summing USD + USDT)."""
    lines: list[str] = [
        md_bold("📊 Daily Digest — Paper Books"),
        md_code(PAPER_BANNER_ALL),
        escape_md_v2("Do not sum USD and USDT."),
        "",
    ]
    for venue in CANONICAL_VENUES:
        quote = VENUE_QUOTE_CURRENCY[venue]
        acc = accounts.get(venue)
        extra = (extra_by_venue or {}).get(venue, {})
        lines.append(md_bold(f"{venue_display_name(venue)} · {venue} ({quote})"))
        if isinstance(acc, AdminAccountResponse):
            trades = extra.get("trades", "-")
            fees = extra.get("fees", "-")
            lines.append(
                escape_md_v2(
                    f"• Equity: {_fmt_money(acc.equity, quote)} · Trades: {trades} · Fees: {fees}"
                )
            )
            lines.append(
                escape_md_v2(
                    f"• Today: {_fmt_money(acc.realized_pnl_today, quote, signed=True)} · "
                    f"Week: {_fmt_money(acc.realized_pnl_week, quote, signed=True)}"
                )
            )
        elif extra:
            lines.append(
                escape_md_v2(
                    f"• Equity: {_fmt_money(extra.get('equity'), quote)} · "
                    f"Today: {_fmt_money(extra.get('realized_pnl_today'), quote, signed=True)} · "
                    f"Week: {_fmt_money(extra.get('realized_pnl_week'), quote, signed=True)}"
                )
            )
        else:
            lines.append(escape_md_v2("• unreachable"))
        lines.append("")
    return "\n".join(lines).rstrip()
