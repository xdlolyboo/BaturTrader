"""Configuration settings for `services/engine`."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from common.config import parse_symbol_list
from common.paper_gate import assert_paper_trading_mode
from engine.domain.enums import VenueId
from engine.strategies.loader import DEFAULT_STRATEGY_MODULE


def _canonical_timeframe(raw: str) -> str:
    key = raw.strip().lower().replace("min", "m")
    return {"1m": "1Min"}.get(key, raw.strip())


class EngineSettings(BaseSettings):
    """Runtime settings for BaturTrade Quantitative Strategy & Decision Engine."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    environment: str = Field(default="local", validation_alias=AliasChoices("ENVIRONMENT", "ENV"))
    trading_mode: str = Field(default="paper", validation_alias="TRADING_MODE")
    service_name: str = Field(default="engine", validation_alias="SERVICE_NAME")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")
    docs_enabled: bool = Field(default=False, validation_alias="DOCS_ENABLED")

    database_url: str = Field(
        default="postgresql://batur:batur@postgres:5432/baturtrade",
        validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_DSN"),
    )
    direct_url: str = Field(
        default="",
        validation_alias=AliasChoices("DIRECT_URL", "DATABASE_URL", "POSTGRES_DSN"),
    )
    redis_url: str = Field(
        default="redis://redis:6379/0",
        validation_alias="REDIS_URL",
    )

    ops_control_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="OPS_CONTROL_TOKEN",
    )
    leader_lease_ttl_ms: int = Field(
        default=15_000,
        ge=3_000,
        le=60_000,
        validation_alias="LEADER_LEASE_TTL_MS",
    )
    engine_health_addr: str = Field(
        default=":8086",
        validation_alias="ENGINE_HEALTH_ADDR",
    )
    engine_strategy_module: str = Field(
        default=DEFAULT_STRATEGY_MODULE,
        validation_alias="ENGINE_STRATEGY_MODULE",
    )

    engine_kill_poll_interval_sec: float = Field(
        default=1.0,
        gt=0.0,
        validation_alias="ENGINE_KILL_POLL_INTERVAL_SEC",
    )
    engine_redis_fail_closed_sec: float = Field(
        default=5.0,
        gt=0.0,
        validation_alias="ENGINE_REDIS_FAIL_CLOSED_SEC",
    )

    trade_symbols_alpaca_paper: str = Field(
        default="BTC/USD,ETH/USD",
        validation_alias="TRADE_SYMBOLS_ALPACA_PAPER",
    )
    trade_symbols_binance_testnet: str = Field(
        default="BTC/USDT,ETH/USDT",
        validation_alias="TRADE_SYMBOLS_BINANCE_TESTNET",
    )
    trade_symbols_bybit_testnet: str = Field(
        default="BTC/USDT,ETH/USDT",
        validation_alias="TRADE_SYMBOLS_BYBIT_TESTNET",
    )
    trade_symbols_okx_demo: str = Field(
        default="BTC/USDT,ETH/USDT",
        validation_alias="TRADE_SYMBOLS_OKX_DEMO",
    )

    bar_timeframe: str = Field(default="1Min", validation_alias="BAR_TIMEFRAME")
    bar_interval_ms: int = Field(default=60_000, gt=0, validation_alias="BAR_INTERVAL_MS")
    engine_max_live_bar_age_ms: int = Field(
        default=0,
        ge=0,
        validation_alias="ENGINE_MAX_LIVE_BAR_AGE_MS",
    )
    sentiment_ttl_sec: int = Field(default=900, gt=0, validation_alias="SENTIMENT_TTL_SEC")

    engine_base_notional: Decimal = Field(
        default=Decimal("50.00"),
        gt=Decimal(0),
        validation_alias="ENGINE_BASE_NOTIONAL",
    )
    engine_max_notional: Decimal = Field(
        default=Decimal("200.00"),
        gt=Decimal(0),
        validation_alias="ENGINE_MAX_NOTIONAL",
    )
    engine_min_notional: Decimal = Field(
        default=Decimal("10.00"),
        gt=Decimal(0),
        validation_alias="ENGINE_MIN_NOTIONAL",
    )
    engine_max_deviation_bps: int = Field(
        default=50,
        gt=0,
        validation_alias="ENGINE_MAX_DEVIATION_BPS",
    )

    fusion_enabled: bool = Field(default=False, validation_alias="FUSION_ENABLED")
    filter_long_min_polarity: float = Field(
        default=-0.25,
        ge=-1.0,
        le=1.0,
        validation_alias="FILTER_LONG_MIN_POLARITY",
    )
    filter_short_max_polarity: float = Field(
        default=0.25,
        ge=-1.0,
        le=1.0,
        validation_alias="FILTER_SHORT_MAX_POLARITY",
    )
    fusion_legit_min: float = Field(
        default=0.70,
        ge=0.0,
        le=1.0,
        validation_alias="FUSION_LEGIT_MIN",
    )

    consumer_group: str = Field(default="cg-decision", validation_alias="ENGINE_CONSUMER_GROUP")
    consumer_name: str = Field(default="engine-1", validation_alias="ENGINE_CONSUMER_NAME")
    orders_requests_stream_override: str = Field(
        default="",
        validation_alias="ORDERS_REQUESTS_STREAM",
    )

    @field_validator("trading_mode")
    @classmethod
    def _enforce_paper_mode(cls, v: str) -> str:
        assert_paper_trading_mode(v)
        return "paper"

    @field_validator("bar_timeframe")
    @classmethod
    def _canonicalize_bar_tf(cls, v: str) -> str:
        return _canonical_timeframe(v)

    @field_validator("orders_requests_stream_override")
    @classmethod
    def _forbid_legacy_orders_stream(cls, v: str) -> str:
        if v.strip() == "orders.requests":
            raise ValueError("Legacy stream 'orders.requests' is forbidden; use orders.requests.{venue}")
        return v.strip()

    @model_validator(mode="after")
    def _validate_notional_bounds(self) -> EngineSettings:
        if self.engine_max_notional < self.engine_base_notional:
            raise ValueError("ENGINE_MAX_NOTIONAL must be >= ENGINE_BASE_NOTIONAL")
        return self

    @property
    def postgres_dsn(self) -> str:
        """Backward-compatible alias for database_url."""
        return self.database_url

    def universe_map(self) -> dict[VenueId, frozenset[str]]:
        """Return per-venue allowed canonical symbol sets."""
        return {
            VenueId.ALPACA_PAPER: frozenset(parse_symbol_list(self.trade_symbols_alpaca_paper)),
            VenueId.BINANCE_TESTNET: frozenset(parse_symbol_list(self.trade_symbols_binance_testnet)),
            VenueId.BYBIT_TESTNET: frozenset(parse_symbol_list(self.trade_symbols_bybit_testnet)),
            VenueId.OKX_DEMO: frozenset(parse_symbol_list(self.trade_symbols_okx_demo)),
        }


@lru_cache(maxsize=1)
def get_settings() -> EngineSettings:
    """Return cached EngineSettings instance."""
    return EngineSettings()
