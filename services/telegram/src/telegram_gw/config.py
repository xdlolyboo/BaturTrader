"""Telegram gateway settings with fail-closed paper mode and secret isolation."""

from __future__ import annotations

import os
import re
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from telegram_gw.venue import CANONICAL_VENUES, VenueId

FORBIDDEN_BROKER_ENV_VARS: tuple[str, ...] = (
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
    "OKX_SECRET_KEY",
    "OKX_API_PASSPHRASE",
    "OKX_PASSPHRASE",
)

_FORBIDDEN_BROKER_KEY_RE = re.compile(
    r"^(ALPACA|BINANCE|BYBIT|OKX)_.*(KEY|SECRET|PASSPHRASE|TOKEN)",
    re.IGNORECASE,
)


def find_leaked_broker_env_vars() -> list[str]:
    """Return sorted list of non-empty broker secret env var names in os.environ."""
    leaked: set[str] = set()
    for name in FORBIDDEN_BROKER_ENV_VARS:
        if os.environ.get(name, "").strip():
            leaked.add(name)
    for name, val in os.environ.items():
        if _FORBIDDEN_BROKER_KEY_RE.match(name) and val.strip():
            leaked.add(name)
    return sorted(leaked)


class TelegramSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None,
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    service_name: str = Field(default="telegram", alias="SERVICE_NAME")
    trading_mode: str = Field(default="", alias="TRADING_MODE")
    telegram_mode: Literal["webhook", "polling"] = Field(default="webhook", alias="TELEGRAM_MODE")
    public_base_url: str = Field(default="", alias="PUBLIC_BASE_URL")
    telegram_health_addr: str = Field(default=":8085", alias="TELEGRAM_HEALTH_ADDR")
    leader_lease_ttl_ms: int = Field(default=15000, ge=3000, le=60000, alias="LEADER_LEASE_TTL_MS")

    redis_url: SecretStr = Field(alias="REDIS_URL")
    ops_control_token: SecretStr = Field(alias="OPS_CONTROL_TOKEN")

    telegram_bot_token: SecretStr = Field(alias="TELEGRAM_BOT_TOKEN")
    telegram_webhook_secret: SecretStr = Field(default=SecretStr(""), alias="TELEGRAM_WEBHOOK_SECRET")
    telegram_allowed_user_ids_raw: str = Field(alias="TELEGRAM_ALLOWED_USER_IDS")
    telegram_chat_id: int = Field(alias="TELEGRAM_CHAT_ID")
    telegram_allow_private_dm: bool = Field(default=True, alias="TELEGRAM_ALLOW_PRIVATE_DM")

    executor_admin_urls: str = Field(
        default=(
            "alpaca_paper=http://executor-alpaca:8081,"
            "binance_testnet=http://executor-binance:8082,"
            "bybit_testnet=http://executor-bybit:8083,"
            "okx_demo=http://executor-okx:8084"
        ),
        alias="EXECUTOR_ADMIN_URLS",
    )
    executor_admin_url_alpaca_paper: str = Field(default="", alias="EXECUTOR_ADMIN_URL_ALPACA_PAPER")
    executor_admin_url_binance_testnet: str = Field(
        default="", alias="EXECUTOR_ADMIN_URL_BINANCE_TESTNET"
    )
    executor_admin_url_bybit_testnet: str = Field(
        default="", alias="EXECUTOR_ADMIN_URL_BYBIT_TESTNET"
    )
    executor_admin_url_okx_demo: str = Field(default="", alias="EXECUTOR_ADMIN_URL_OKX_DEMO")

    engine_health_url: str = Field(default="http://engine:8086", alias="ENGINE_HEALTH_URL")
    ingest_health_url: str = Field(default="", alias="INGEST_HEALTH_URL")

    telegram_bridge_reports: bool = Field(default=True, alias="TELEGRAM_BRIDGE_REPORTS")
    telegram_bridge_sentiment: bool = Field(default=False, alias="TELEGRAM_BRIDGE_SENTIMENT")
    telegram_alert_partials: bool = Field(default=False, alias="TELEGRAM_ALERT_PARTIALS")
    telegram_pnl_hourly: bool = Field(default=False, alias="TELEGRAM_PNL_HOURLY")
    telegram_digest_cron: str = Field(default="5 0 * * *", alias="TELEGRAM_DIGEST_CRON")
    telegram_digest_coalesce_s: int = Field(default=120, ge=1, alias="TELEGRAM_DIGEST_COALESCE_S")

    docs_enabled: bool = Field(default=False, alias="DOCS_ENABLED")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    allow_colocated_cloud: bool = Field(default=False, exclude=True)

    @field_validator("trading_mode")
    @classmethod
    def _validate_paper_mode(cls, v: str) -> str:
        if v != "paper":
            raise ValueError(
                "TRADING_MODE must be exactly 'paper' (case-sensitive). Live mode is forbidden."
            )
        return v

    @property
    def allowed_user_ids(self) -> set[int]:
        ids = {int(tok.strip()) for tok in self.telegram_allowed_user_ids_raw.split(",") if tok.strip()}
        if not ids:
            raise ValueError("TELEGRAM_ALLOWED_USER_IDS must contain at least one integer user ID.")
        return ids

    @property
    def executor_admin_url_map(self) -> dict[VenueId, str]:
        mapping: dict[VenueId, str] = {}
        if self.executor_admin_urls.strip():
            for pair in self.executor_admin_urls.split(","):
                pair = pair.strip()
                if not pair:
                    continue
                if "=" not in pair:
                    raise ValueError(
                        f"Invalid EXECUTOR_ADMIN_URLS entry '{pair}': must be '<venue>=<http(s)://url>'"
                    )
                k, url = pair.split("=", 1)
                k_clean = k.strip()
                url_clean = url.strip().rstrip("/")
                if k_clean not in CANONICAL_VENUES:
                    raise ValueError(f"Unknown venue '{k_clean}' in EXECUTOR_ADMIN_URLS")
                mapping[k_clean] = url_clean  # type: ignore[index]

        overrides: dict[VenueId, str] = {
            "alpaca_paper": self.executor_admin_url_alpaca_paper.strip().rstrip("/"),
            "binance_testnet": self.executor_admin_url_binance_testnet.strip().rstrip("/"),
            "bybit_testnet": self.executor_admin_url_bybit_testnet.strip().rstrip("/"),
            "okx_demo": self.executor_admin_url_okx_demo.strip().rstrip("/"),
        }
        for venue, override_url in overrides.items():
            if override_url:
                mapping[venue] = override_url

        for venue in CANONICAL_VENUES:
            url = mapping.get(venue, "")
            if not url.startswith(("http://", "https://")):
                raise ValueError(f"Missing or invalid admin URL for venue '{venue}': '{url}'")
        return mapping

    @model_validator(mode="after")
    def _enforce_security_invariants(self) -> TelegramSettings:
        if not self.allow_colocated_cloud:
            leaked = find_leaked_broker_env_vars()
            if leaked:
                raise ValueError(
                    "FATAL SECRET ISOLATION BREACH: broker credentials present in "
                    f"telegram environment: {leaked}"
                )
        if os.environ.get("EXECUTOR_ADMIN_URL", "").strip():
            raise ValueError(
                "Legacy singular EXECUTOR_ADMIN_URL is retired; use EXECUTOR_ADMIN_URLS."
            )
        if not self.redis_url.get_secret_value().strip():
            raise ValueError("REDIS_URL is required.")
        if not self.telegram_bot_token.get_secret_value().strip():
            raise ValueError("TELEGRAM_BOT_TOKEN is required.")
        if not self.ops_control_token.get_secret_value().strip():
            raise ValueError("OPS_CONTROL_TOKEN is required.")
        if self.telegram_mode == "webhook":
            if not self.telegram_webhook_secret.get_secret_value().strip():
                raise ValueError("TELEGRAM_WEBHOOK_SECRET is required when TELEGRAM_MODE=webhook.")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("PUBLIC_BASE_URL must be an https:// URL when TELEGRAM_MODE=webhook.")
        _ = self.allowed_user_ids
        _ = self.executor_admin_url_map
        return self


def load_settings() -> TelegramSettings:
    """Load and validate TelegramSettings from environment variables."""
    return TelegramSettings()  # type: ignore[call-arg]
