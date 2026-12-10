"""Tests for fail-closed paper mode, broker secret isolation, and URL parsing."""

from __future__ import annotations

import pytest
from tg_test_helpers import make_settings

from telegram_gw.config import TelegramSettings


@pytest.mark.usefixtures("clean_broker_env")
@pytest.mark.parametrize(
    "env_key",
    [
        "ALPACA_API_KEY",
        "ALPACA_API_SECRET",
        "ALPACA_API_KEY_ID",
        "ALPACA_SECRET_KEY",
        "BINANCE_API_KEY",
        "BINANCE_API_SECRET",
        "BYBIT_API_KEY",
        "BYBIT_API_SECRET",
        "OKX_API_KEY",
        "OKX_API_SECRET",
        "OKX_API_PASSPHRASE",
        "OKX_PASSPHRASE",
    ],
)
def test_broker_secret_env_fails_closed(
    monkeypatch: pytest.MonkeyPatch, env_key: str
) -> None:
    """Any non-empty broker credential env var must abort TelegramSettings startup."""
    monkeypatch.setenv(env_key, "non-empty-secret-value")
    with pytest.raises(ValueError, match="FATAL SECRET ISOLATION BREACH"):
        make_settings()


@pytest.mark.usefixtures("clean_broker_env")
def test_trading_mode_fail_closed_and_alpaca_flag_insufficient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TRADING_MODE != 'paper' refuses start even if ALPACA_IS_PAPER=true."""
    monkeypatch.setenv("ALPACA_IS_PAPER", "true")
    with pytest.raises(ValueError, match="TRADING_MODE"):
        make_settings(TRADING_MODE="live")
    with pytest.raises(ValueError, match="TRADING_MODE"):
        make_settings(TRADING_MODE="PAPER")
    with pytest.raises(ValueError, match="TRADING_MODE"):
        make_settings(TRADING_MODE="")


@pytest.mark.usefixtures("clean_broker_env")
def test_parse_executor_admin_urls_defaults_and_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify :8081-:8086 defaults, FastAPI Cloud HTTPS URLs, and legacy URL rejection."""
    settings = TelegramSettings(
        TRADING_MODE="paper",
        TELEGRAM_MODE="polling",
        REDIS_URL="redis://localhost:6379/0",
        OPS_CONTROL_TOKEN="ops-secret-token",
        TELEGRAM_BOT_TOKEN="123456:ABC-DEF",
        TELEGRAM_ALLOWED_USER_IDS="111,222",
        TELEGRAM_CHAT_ID=-100999,
    )
    assert settings.telegram_health_addr == ":8085"
    assert settings.engine_health_url == "http://engine:8086"
    assert settings.telegram_bridge_reports is True
    assert settings.executor_admin_url_map == {
        "alpaca_paper": "http://executor-alpaca:8081",
        "binance_testnet": "http://executor-binance:8082",
        "bybit_testnet": "http://executor-bybit:8083",
        "okx_demo": "http://executor-okx:8084",
    }

    cloud_settings = make_settings(
        TELEGRAM_MODE="webhook",
        PUBLIC_BASE_URL="https://batur-telegram.fastapicloud.dev",
        TELEGRAM_WEBHOOK_SECRET="secret-hex",
        EXECUTOR_ADMIN_URL_OKX_DEMO="https://custom-okx.fastapicloud.dev/",
    )
    assert cloud_settings.executor_admin_url_map["okx_demo"] == "https://custom-okx.fastapicloud.dev"

    monkeypatch.setenv("EXECUTOR_ADMIN_URL", "http://executor:8081")
    with pytest.raises(ValueError, match="EXECUTOR_ADMIN_URL"):
        make_settings()


@pytest.mark.usefixtures("clean_broker_env")
def test_webhook_mode_requires_secret_and_https_base_url() -> None:
    """Webhook mode fails closed without TELEGRAM_WEBHOOK_SECRET and https PUBLIC_BASE_URL."""
    with pytest.raises(ValueError, match="TELEGRAM_WEBHOOK_SECRET"):
        make_settings(
            TELEGRAM_MODE="webhook",
            TELEGRAM_WEBHOOK_SECRET="",
            PUBLIC_BASE_URL="https://batur-telegram.fastapicloud.dev",
        )
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        make_settings(
            TELEGRAM_MODE="webhook",
            TELEGRAM_WEBHOOK_SECRET="whsec",
            PUBLIC_BASE_URL="http://insecure.example.com",
        )
