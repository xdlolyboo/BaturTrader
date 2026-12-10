"""Shared helper constants and doubles for telegram_gw offline tests."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage

_TELEGRAM_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _TELEGRAM_SRC not in sys.path:
    sys.path.insert(0, _TELEGRAM_SRC)

from telegram_gw.config import TelegramSettings
from telegram_gw.venue import VenueId

TEST_EXECUTOR_URLS: dict[VenueId, str] = {
    "alpaca_paper": "https://batur-executor-alpaca.fastapicloud.dev",
    "binance_testnet": "https://batur-executor-binance.fastapicloud.dev",
    "bybit_testnet": "https://batur-executor-bybit.fastapicloud.dev",
    "okx_demo": "https://batur-executor-okx.fastapicloud.dev",
}
TEST_ENGINE_URL = "https://batur-engine.fastapicloud.dev"


class DummyBot:
    """In-memory aiogram Bot double capturing sent and edited messages."""

    def __init__(self, *, fail_md_v2_once: bool = False) -> None:
        self.id = 123456
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.fail_md_v2_once = fail_md_v2_once

    async def me(self) -> SimpleNamespace:
        return SimpleNamespace(id=self.id, username="batur_ops_bot", is_bot=True)

    async def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        parse_mode: str | None = None,
        reply_markup: Any = None,
    ) -> SimpleNamespace:
        if self.fail_md_v2_once and parse_mode is not None:
            self.fail_md_v2_once = False
            raise TelegramBadRequest(
                method=SendMessage(chat_id=chat_id, text=text),
                message="Bad Request: can't parse entities",
            )
        entry = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": reply_markup,
        }
        self.sent.append(entry)
        return SimpleNamespace(message_id=len(self.sent) + 100, chat=SimpleNamespace(id=chat_id))

    async def edit_message_text(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        parse_mode: str | None = None,
        reply_markup: Any = None,
    ) -> SimpleNamespace:
        if self.fail_md_v2_once and parse_mode is not None:
            self.fail_md_v2_once = False
            raise TelegramBadRequest(
                method=SendMessage(chat_id=chat_id, text=text),
                message="Bad Request: can't parse entities",
            )
        entry = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": reply_markup,
        }
        self.edited.append(entry)
        return SimpleNamespace(message_id=message_id, chat=SimpleNamespace(id=chat_id))


def make_settings(**overrides: Any) -> TelegramSettings:
    """Build valid paper-mode TelegramSettings for offline tests."""
    urls_str = ",".join(f"{k}={v}" for k, v in TEST_EXECUTOR_URLS.items())
    defaults: dict[str, Any] = {
        "TRADING_MODE": "paper",
        "TELEGRAM_MODE": "polling",
        "REDIS_URL": "redis://localhost:6379/0",
        "OPS_CONTROL_TOKEN": "ops-test-token",
        "TELEGRAM_BOT_TOKEN": "123456:TEST-BOT-TOKEN",
        "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret",
        "TELEGRAM_ALLOWED_USER_IDS": "111,222",
        "TELEGRAM_CHAT_ID": -100999,
        "TELEGRAM_ALLOW_PRIVATE_DM": True,
        "EXECUTOR_ADMIN_URLS": urls_str,
        "ENGINE_HEALTH_URL": TEST_ENGINE_URL,
    }
    defaults.update(overrides)
    return TelegramSettings(**defaults)
