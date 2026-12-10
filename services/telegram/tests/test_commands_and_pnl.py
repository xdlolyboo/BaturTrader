"""Tests for /pnl (daily+weekly+separate USD/USDT), /status, /positions, /orders, and /<venue>-*."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import respx
from aiogram.types import Message, Update
from tg_test_helpers import TEST_ENGINE_URL, TEST_EXECUTOR_URLS

from telegram_gw.models import AdminAccountResponse
from telegram_gw.router import build_router
from telegram_gw.templates import format_pnl_message, send_or_edit_md_v2


def _make_message(text: str, user_id: int = 111, chat_id: int = -100999) -> Message:
    return Message.model_validate(
        {
            "message_id": 10,
            "date": 1772668800,
            "chat": {"id": chat_id, "type": "supergroup"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Operator"},
            "text": text,
        }
    )


def _make_update(update_id: int, text: str) -> Update:
    return Update(update_id=update_id, message=_make_message(text))


def test_pnl_daily_and_weekly_separate_usd_usdt_subtotals() -> None:
    """/pnl renders daily + weekly realized PnL per book and never sums USD + USDT."""
    accounts = {
        "alpaca_paper": AdminAccountResponse(
            venue="alpaca_paper",
            quote_currency="USD",
            equity=Decimal("10045.20"),
            cash=Decimal("9402.10"),
            buying_power=Decimal("9402.10"),
            unrealized_pnl=Decimal("0.60"),
            realized_pnl_today=Decimal("12.10"),
            realized_pnl_week=Decimal("45.20"),
        ),
        "binance_testnet": AdminAccountResponse(
            venue="binance_testnet",
            quote_currency="USDT",
            equity=Decimal("10000.00"),
            cash=Decimal("10000.00"),
            buying_power=Decimal("10000.00"),
            unrealized_pnl=Decimal("0.00"),
            realized_pnl_today=Decimal("-2.00"),
            realized_pnl_week=Decimal("14.50"),
        ),
        "bybit_testnet": AdminAccountResponse(
            venue="bybit_testnet",
            quote_currency="USDT",
            equity=Decimal("10001.10"),
            cash=Decimal("9360.00"),
            buying_power=Decimal("9360.00"),
            unrealized_pnl=Decimal("1.10"),
            realized_pnl_today=Decimal("1.10"),
            realized_pnl_week=Decimal("19.80"),
        ),
        "okx_demo": AdminAccountResponse(
            venue="okx_demo",
            quote_currency="USDT",
            equity=Decimal("10040.10"),
            cash=Decimal("9000.00"),
            buying_power=Decimal("9000.00"),
            unrealized_pnl=Decimal("0.60"),
            realized_pnl_today=Decimal("12.00"),
            realized_pnl_week=Decimal("42.10"),
        ),
    }
    rendered = format_pnl_message(accounts).replace("\\", "")
    assert "Today (1d): +12.10 | Week (7d): +45.20 USD" in rendered
    assert (
        "USD Subtotal (1/1 books): Equity 10045.20 | uPnL +0.60 | 1d +12.10 | 7d +45.20 USD"
        in rendered
    )
    assert (
        "USDT Subtotal (3/3 books): Equity 30041.20 | uPnL +1.70 | 1d +11.10 | 7d +76.40 USDT"
        in rendered
    )
    assert "40086.40" not in rendered


@pytest.mark.asyncio
@respx.mock
async def test_prefixed_inspect_routes_to_single_venue(
    gateway_ctx: SimpleNamespace,
) -> None:
    """/<venue>-* queries ONLY that venue's GET route; unknown venues make 0 HTTP calls."""
    from aiogram import Dispatcher

    dp = Dispatcher()
    dp.include_router(build_router())

    bin_assets = respx.get(f"{TEST_EXECUTOR_URLS['binance_testnet']}/admin/assets").mock(
        return_value=httpx.Response(
            200,
            json={
                "venue": "binance_testnet",
                "quote_currency": "USDT",
                "assets": [{"asset": "USDT", "available": "10000.00", "locked": "0"}],
            },
        )
    )
    okx_actions = respx.get(f"{TEST_EXECUTOR_URLS['okx_demo']}/admin/actions").mock(
        return_value=httpx.Response(
            200,
            json={
                "venue": "okx_demo",
                "actions": [
                    {
                        "ts": "2026-12-10T09:00:00Z",
                        "kind": "FILL",
                        "symbol": "BTC/USDT",
                        "side": "BUY",
                        "qty": "0.01",
                        "price": "64280.50",
                        "client_order_id": "coid-okx-1",
                        "status": "FILLED",
                    }
                ],
            },
        )
    )
    alp_pnl = respx.get(f"{TEST_EXECUTOR_URLS['alpaca_paper']}/admin/account").mock(
        return_value=httpx.Response(
            200,
            json={
                "venue": "alpaca_paper",
                "quote_currency": "USD",
                "equity": "10045.20",
                "cash": "9402.10",
                "buying_power": "9402.10",
                "unrealized_pnl": "0.60",
                "realized_pnl_today": "12.10",
                "realized_pnl_week": "45.20",
            },
        )
    )
    byb_orders = respx.get(f"{TEST_EXECUTOR_URLS['bybit_testnet']}/admin/orders").mock(
        return_value=httpx.Response(200, json={"venue": "bybit_testnet", "orders": []})
    )

    await dp.feed_update(gateway_ctx.bot, _make_update(1, "/binance-assets"), ctx=gateway_ctx)
    await dp.feed_update(gateway_ctx.bot, _make_update(2, "/okx-last-10-actions"), ctx=gateway_ctx)
    await dp.feed_update(gateway_ctx.bot, _make_update(3, "/alpaca-pnl"), ctx=gateway_ctx)
    await dp.feed_update(gateway_ctx.bot, _make_update(4, "/bybit-orders"), ctx=gateway_ctx)
    await dp.feed_update(gateway_ctx.bot, _make_update(5, "/ftx-assets"), ctx=gateway_ctx)

    assert bin_assets.call_count == 1
    assert okx_actions.call_count == 1
    assert okx_actions.calls[0].request.url.params["limit"] == "10"
    assert alp_pnl.call_count == 1
    assert byb_orders.call_count == 1

    assert len(gateway_ctx.bot.sent) == 5
    assert "binance_testnet" in gateway_ctx.bot.sent[0]["text"].replace("\\", "")
    assert "coid-okx-1" in gateway_ctx.bot.sent[1]["text"]
    assert "Week (7d): +45.20 USD" in gateway_ctx.bot.sent[2]["text"].replace("\\", "")
    assert "Open Orders (bybit_testnet)" in gateway_ctx.bot.sent[3]["text"].replace("\\", "")
    assert "Unknown venue 'ftx'" in gateway_ctx.bot.sent[4]["text"].replace("\\", "")


@pytest.mark.asyncio
@respx.mock
async def test_status_positions_and_plain_text_fallback(
    gateway_ctx: SimpleNamespace,
) -> None:
    """Verify /status composite fan-in, /positions USD/USDT separation, and MDv2 fallback."""
    from aiogram import Dispatcher

    dp = Dispatcher()
    dp.include_router(build_router())

    await gateway_ctx.redis.set("ops:engine:heartbeat", "1772668800000")
    respx.get(f"{TEST_ENGINE_URL}/healthz").mock(
        return_value=httpx.Response(
            200, json={"status": "ok", "ok": True, "paused": False, "killed": False, "last_bar_age_ms": 4000}
        )
    )
    respx.get(f"{TEST_ENGINE_URL}/admin/lanes").mock(
        return_value=httpx.Response(
            200,
            json={
                "service": "engine",
                "is_leader": True,
                "fencing_token": 1,
                "global_killed": False,
                "paused": False,
                "redis_degraded": False,
                "lanes": {},
            },
        )
    )
    for venue, base in TEST_EXECUTOR_URLS.items():
        respx.get(f"{base}/healthz").mock(
            return_value=httpx.Response(200, json={"status": "ok", "venue": venue})
        )
        respx.get(f"{base}/admin/kill-switch").mock(
            return_value=httpx.Response(
                200, json={"venue": venue, "armed": False, "venue_armed": False, "global_armed": False}
            )
        )
        respx.get(f"{base}/admin/positions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "venue": venue,
                    "positions": [
                        {
                            "symbol": "BTC/USD" if venue == "alpaca_paper" else "BTC/USDT",
                            "qty": "0.1",
                            "avg_entry_price": "60000",
                            "market_price": "61000",
                            "market_value": "6100",
                            "unrealized_pnl": "100.00",
                            "side": "BUY",
                        }
                    ],
                },
            )
        )

    await dp.feed_update(gateway_ctx.bot, _make_update(10, "/status"), ctx=gateway_ctx)
    await dp.feed_update(gateway_ctx.bot, _make_update(11, "/positions"), ctx=gateway_ctx)

    status_text = gateway_ctx.bot.sent[0]["text"].replace("\\", "")
    assert "Trading: PAPER-ACTIVE" in status_text
    assert "okx_demo" in status_text

    pos_text = gateway_ctx.bot.sent[1]["text"].replace("\\", "")
    assert "USD Subtotal (1/1 books): uPnL +100.00 USD" in pos_text
    assert "USDT Subtotal (3/3 books): uPnL +300.00 USDT" in pos_text

    # MarkdownV2 parse error fallback retries once with parse_mode=None
    gateway_ctx.bot.fail_md_v2_once = True
    await send_or_edit_md_v2(gateway_ctx.bot, chat_id=-100999, text="Hello\\.")
    assert gateway_ctx.bot.sent[-1]["parse_mode"] is None
    assert gateway_ctx.bot.sent[-1]["text"] == "Hello."
