"""Tests for NotificationEvent.venue priority, payload_dict, fill dedup, sentiment, and digest."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import respx
from tg_test_helpers import TEST_EXECUTOR_URLS

from common.contracts import (
    ExecutionReportEvent,
    NotificationEvent,
    NotificationKind,
    NotificationSeverity,
    OrderStatus,
    SentimentScoreEvent,
    SuggestedAction,
)
from telegram_gw.alerts import (
    emit_daily_digest_snapshot,
    process_notification_event,
    resolve_notification_venue,
)
from telegram_gw.bridge_reports import process_execution_report
from telegram_gw.bridge_sentiment import process_sentiment_event


@pytest.mark.asyncio
async def test_notification_venue_field_10_primary_and_fill_dedup(
    gateway_ctx: SimpleNamespace,
) -> None:
    """NotificationEvent.venue is primary over payload_dict; fills dedup across bridge + alerts."""
    # Field 10 wins even if payload_json carries another venue
    ev_primary = NotificationEvent(
        event_id=str(uuid.uuid4()),
        timestamp_ms=1772668800000,
        severity=NotificationSeverity.INFO,
        kind=NotificationKind.FILL,
        title="Fill",
        body="Filled BTC/USDT",
        symbol="BTC/USDT",
        client_order_id="coid-dup-1",
        venue="okx_demo",
        payload_json=json.dumps(
            {
                "venue": "binance_testnet",
                "exec_id": "exec-99",
                "status": "FILLED",
                "side": "BUY",
                "avg_fill_price": "64280.50",
                "filled_qty": "0.01",
            }
        ),
    )
    assert isinstance(ev_primary.payload_json, str)
    assert resolve_notification_venue(ev_primary) == "okx_demo"

    # Fallback to payload_dict["venue"] when event.venue is empty (e.g. SYSTEM)
    ev_fallback = NotificationEvent(
        event_id=str(uuid.uuid4()),
        timestamp_ms=1772668800001,
        severity=NotificationSeverity.WARN,
        kind=NotificationKind.SYSTEM,
        title="System Notice",
        body="Reconnected",
        venue="",
        payload_json=json.dumps({"venue": "bybit_testnet"}),
    )
    assert resolve_notification_venue(ev_fallback) == "bybit_testnet"

    # Identical fill arrives on orders.reports (cg-ops) FIRST, then notifications.outbound (cg-telegram)
    report = ExecutionReportEvent(
        event_id=str(uuid.uuid4()),
        client_order_id="coid-dup-1",
        broker_order_id="brk-1",
        exec_id="exec-99",
        symbol="BTC/USDT",
        status=OrderStatus.FILLED,
        filled_qty=Decimal("0.01"),
        remaining_qty=Decimal(0),
        avg_fill_price=Decimal("64280.50"),
        timestamp_ms=1772668800000,
        venue="okx_demo",
    )
    sent_from_bridge = await process_execution_report(gateway_ctx, report)
    sent_from_notify = await process_notification_event(gateway_ctx, ev_primary)
    assert sent_from_bridge is True
    assert sent_from_notify is False
    assert len(gateway_ctx.bot.sent) == 1
    assert "okx_demo" in gateway_ctx.bot.sent[0]["text"].replace("\\", "")

    # Telegram-originated COMMAND_ACK must be suppressed
    ack = NotificationEvent(
        event_id=str(uuid.uuid4()),
        timestamp_ms=1772668800002,
        severity=NotificationSeverity.WARN,
        kind=NotificationKind.COMMAND_ACK,
        title="Ack",
        body="Paused",
        venue="",
        payload_json=json.dumps({"source": "telegram", "command": "PAUSE"}),
    )
    assert await process_notification_event(gateway_ctx, ack) is False
    assert len(gateway_ctx.bot.sent) == 1


@pytest.mark.asyncio
async def test_sentiment_bridge_thresholds(gateway_ctx: SimpleNamespace) -> None:
    """Only llm_verified + |raw_score| >= 0.70 + urgency_weight >= 0.50 are dispatched."""
    low = SentimentScoreEvent(
        event_id=str(uuid.uuid4()),
        source_id="rss-1",
        symbol="ETH/USD",
        timestamp_ms=1772668800000,
        headline="Minor noise",
        raw_score=0.40,
        legit_flag=True,
        legitimacy_score=0.80,
        urgency_weight=0.90,
        llm_verified=True,
        suggested_action=SuggestedAction.NONE,
    )
    assert await process_sentiment_event(gateway_ctx, low) is False

    high = SentimentScoreEvent(
        event_id=str(uuid.uuid4()),
        source_id="rss-2",
        symbol="ETH/USD",
        timestamp_ms=1772668800001,
        headline="SEC Approves Framework",
        raw_score=0.89,
        legit_flag=True,
        legitimacy_score=0.95,
        urgency_weight=0.80,
        llm_verified=True,
        suggested_action=SuggestedAction.BULLISH_IMPULSE,
    )
    assert await process_sentiment_event(gateway_ctx, high) is True
    # Duplicate event_id suppressed
    assert await process_sentiment_event(gateway_ctx, high) is False
    assert len(gateway_ctx.bot.sent) == 1
    assert "BULLISH_IMPULSE" in gateway_ctx.bot.sent[0]["text"].replace("\\", "")


@pytest.mark.asyncio
@respx.mock
async def test_daily_digest_once_per_utc_day(gateway_ctx: SimpleNamespace) -> None:
    """emit_daily_digest_snapshot sends at most once per UTC day without summing USD + USDT."""
    for venue, base in TEST_EXECUTOR_URLS.items():
        quote = "USD" if venue == "alpaca_paper" else "USDT"
        respx.get(f"{base}/admin/account").mock(
            return_value=httpx.Response(
                200,
                json={
                    "venue": venue,
                    "quote_currency": quote,
                    "equity": "10000.00",
                    "cash": "10000.00",
                    "buying_power": "10000.00",
                    "unrealized_pnl": "0.00",
                    "realized_pnl_today": "5.00",
                    "realized_pnl_week": "20.00",
                },
            )
        )

    assert await emit_daily_digest_snapshot(gateway_ctx) is True
    assert await emit_daily_digest_snapshot(gateway_ctx) is False
    assert len(gateway_ctx.bot.sent) == 1
    rendered = gateway_ctx.bot.sent[0]["text"].replace("\\", "")
    assert "Do not sum USD and USDT" in rendered
    assert "alpaca_paper (USD)" in rendered
    assert "okx_demo (USDT)" in rendered


@pytest.mark.asyncio
async def test_daily_pnl_notification_formats_decimals_without_trailing_zeros(
    gateway_ctx: SimpleNamespace,
) -> None:
    """DAILY_PNL notifications format 18-scale decimals cleanly without duplicating body."""
    ev = NotificationEvent(
        event_id=str(uuid.uuid4()),
        timestamp_ms=1772668800000,
        severity=NotificationSeverity.INFO,
        kind=NotificationKind.DAILY_PNL,
        title="binance_testnet PnL summary",
        body="equity=59612.740000000000000000 USDT 1d=49612.740000000000000000",
        venue="binance_testnet",
        payload_json=json.dumps(
            {
                "venue": "binance_testnet",
                "currency": "USDT",
                "equity": "59612.740000000000000000",
                "unrealized_pnl": "0.000000000000000000",
                "realized_pnl_today": "49612.740000000000000000",
                "realized_pnl_week": "49612.740000000000000000",
            }
        ),
    )
    assert await process_notification_event(gateway_ctx, ev) is True
    rendered = gateway_ctx.bot.sent[-1]["text"].replace("\\", "")
    assert "59,612.74 USDT" in rendered
    assert "+49,612.74 USDT" in rendered
    assert "000000" not in rendered
    assert "equity=" not in rendered
