"""Executor configuration loaded from environment variables."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from executor.domain import Venue


class ExecutorSettings(BaseSettings):
    """Validated runtime settings for a single-venue executor process."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Core runtime & identity
    trading_mode: str = Field("paper", validation_alias="TRADING_MODE")
    environment: Literal["local", "cloud", "vps"] = Field(
        "local", validation_alias=AliasChoices("ENVIRONMENT", "ENV")
    )
    executor_broker: Venue = Field(..., validation_alias="EXECUTOR_BROKER")
    service_name: str = Field("", validation_alias="SERVICE_NAME")
    public_base_url: str = Field("", validation_alias="PUBLIC_BASE_URL")
    executor_admin_addr: str = Field(":8081", validation_alias="EXECUTOR_ADMIN_ADDR")
    ops_control_token: SecretStr = Field(..., validation_alias="OPS_CONTROL_TOKEN")
    docs_enabled: bool = Field(False, validation_alias="DOCS_ENABLED")
    log_level: str = Field("INFO", validation_alias="LOG_LEVEL")

    # Infrastructure (DATABASE_URL & REDIS_URL canonical; POSTGRES_DSN alias)
    database_url: SecretStr = Field(
        ..., validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_DSN")
    )
    redis_url: SecretStr = Field(..., validation_alias="REDIS_URL")

    # Leader lease & handover / disconnect timings
    leader_lease_ttl_ms: int = Field(
        15000, ge=3000, le=60000, validation_alias="LEADER_LEASE_TTL_MS"
    )
    executor_drain_timeout_s: float = Field(5.0, validation_alias="EXECUTOR_DRAIN_TIMEOUT_S")
    disconnect_cancel_threshold_sec: float = Field(
        30.0, validation_alias="DISCONNECT_CANCEL_THRESHOLD_SEC"
    )
    executor_cancel_on_start: bool = Field(False, validation_alias="EXECUTOR_CANCEL_ON_START")

    # Risk & reconcile knobs
    executor_max_notional_usd: Decimal = Field(
        Decimal(5000), validation_alias="EXECUTOR_MAX_NOTIONAL_USD"
    )
    executor_daily_max_loss_usd: Decimal = Field(
        Decimal(500), validation_alias="EXECUTOR_DAILY_MAX_LOSS_USD"
    )
    executor_fat_finger_bps: int = Field(150, validation_alias="EXECUTOR_FAT_FINGER_BPS")
    executor_price_max_age_ms: int = Field(90000, validation_alias="EXECUTOR_PRICE_MAX_AGE_MS")
    executor_reconcile_interval_s: float = Field(
        15.0, validation_alias="EXECUTOR_RECONCILE_INTERVAL_S"
    )
    executor_order_poll_interval_ms: int = Field(
        2000, validation_alias="EXECUTOR_ORDER_POLL_INTERVAL_MS"
    )
    executor_max_open_orders: int = Field(20, validation_alias="EXECUTOR_MAX_OPEN_ORDERS")
    executor_pnl_notify_interval_s: float = Field(
        3600.0, validation_alias="EXECUTOR_PNL_NOTIFY_INTERVAL_S"
    )

    # Alpaca Paper
    alpaca_api_key: SecretStr = Field(SecretStr(""), validation_alias="ALPACA_API_KEY")
    alpaca_api_secret: SecretStr = Field(SecretStr(""), validation_alias="ALPACA_API_SECRET")
    alpaca_is_paper: bool = Field(True, validation_alias="ALPACA_IS_PAPER")
    alpaca_trade_api_url: str = Field(
        "https://paper-api.alpaca.markets", validation_alias="ALPACA_TRADE_API_URL"
    )
    alpaca_trade_wss_url: str = Field(
        "wss://paper-api.alpaca.markets/stream", validation_alias="ALPACA_TRADE_WSS_URL"
    )

    # Binance Spot Testnet
    binance_api_key: SecretStr = Field(SecretStr(""), validation_alias="BINANCE_API_KEY")
    binance_api_secret: SecretStr = Field(SecretStr(""), validation_alias="BINANCE_API_SECRET")
    binance_rest_url: str = Field(
        "https://testnet.binance.vision/api", validation_alias="BINANCE_REST_URL"
    )
    binance_ws_stream_url: str = Field(
        "wss://stream.testnet.binance.vision/ws", validation_alias="BINANCE_WS_STREAM_URL"
    )
    binance_ws_api_url: str = Field(
        "wss://ws-api.testnet.binance.vision/ws-api/v3",
        validation_alias="BINANCE_WS_API_URL",
    )

    # Bybit V5 Spot Testnet
    bybit_api_key: SecretStr = Field(SecretStr(""), validation_alias="BYBIT_API_KEY")
    bybit_api_secret: SecretStr = Field(SecretStr(""), validation_alias="BYBIT_API_SECRET")
    bybit_rest_url: str = Field(
        "https://api-testnet.bybit.com", validation_alias="BYBIT_REST_URL"
    )
    bybit_ws_private_url: str = Field(
        "wss://stream-testnet.bybit.com/v5/private",
        validation_alias="BYBIT_WS_PRIVATE_URL",
    )

    # OKX Demo
    okx_api_key: SecretStr = Field(SecretStr(""), validation_alias="OKX_API_KEY")
    okx_api_secret: SecretStr = Field(SecretStr(""), validation_alias="OKX_API_SECRET")
    okx_api_passphrase: SecretStr = Field(SecretStr(""), validation_alias="OKX_API_PASSPHRASE")
    okx_simulated_trading: str = Field("1", validation_alias="OKX_SIMULATED_TRADING")
    okx_rest_url: str = Field("https://openapi.okx.com", validation_alias="OKX_REST_URL")
    okx_ws_private_url: str = Field(
        "wss://wspap.okx.com:8443/ws/v5/private",
        validation_alias="OKX_WS_PRIVATE_URL",
    )

    @property
    def postgres_dsn(self) -> str:
        """Backward-compatible alias for database_url."""
        return self.database_url.get_secret_value()

    @model_validator(mode="after")
    def _validate_paper_and_venue_isolation(self) -> ExecutorSettings:
        if self.trading_mode.strip() != "paper":
            raise ValueError(f"TRADING_MODE must be 'paper', got {self.trading_mode!r}")
        self.trading_mode = "paper"
        if not self.ops_control_token.get_secret_value().strip():
            raise ValueError("OPS_CONTROL_TOKEN cannot be empty")
        if not self.service_name:
            self.service_name = f"executor-{self.executor_broker.value}"
        if self.executor_broker == Venue.OKX_DEMO and self.okx_simulated_trading.strip() != "1":
            raise ValueError(
                "OKX_SIMULATED_TRADING=1 is required when EXECUTOR_BROKER=okx_demo"
            )
        if self.executor_broker == Venue.ALPACA_PAPER and not self.alpaca_is_paper:
            raise ValueError(
                "ALPACA_IS_PAPER=true is required when EXECUTOR_BROKER=alpaca_paper"
            )
        return self
