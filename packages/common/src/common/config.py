"""Shared Pydantic BaseSettings configuration and env alias resolution."""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def parse_symbol_list(raw: str) -> list[str]:
    """Parse comma-separated canonical BASE/QUOTE symbols."""
    return [item.strip() for item in raw.split(",") if item.strip()]


class CommonSettings(BaseSettings):
    """Shared runtime configuration across all BaturTrade backend services."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    environment: str = Field(default="local", validation_alias=AliasChoices("ENVIRONMENT", "ENV"))
    trading_mode: str = Field(default="paper", validation_alias="TRADING_MODE")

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

    service_name: str = Field(default="baturtrade", validation_alias="SERVICE_NAME")
    leader_lease_ttl_ms: int = Field(
        default=15000,
        ge=3000,
        le=60000,
        validation_alias="LEADER_LEASE_TTL_MS",
    )
    ops_control_token: str = Field(default="", validation_alias="OPS_CONTROL_TOKEN")
    docs_enabled: bool = Field(default=False, validation_alias="DOCS_ENABLED")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @field_validator("trading_mode")
    @classmethod
    def _enforce_paper_mode(cls, v: str) -> str:
        if v.strip() != "paper":
            raise ValueError(f"TRADING_MODE must be 'paper', got {v!r}")
        return "paper"

    @property
    def postgres_dsn(self) -> str:
        """Backward-compatible alias for database_url."""
        return self.database_url

    @property
    def effective_direct_url(self) -> str:
        """Preferred DSN for transactional Alembic migrations."""
        return self.direct_url or self.database_url


class IngestSymbolSettings(BaseSettings):
    """Canonical ingest symbol environment resolution with short-name aliases (§5.1)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    symbols_alpaca_paper: str = Field(
        default="BTC/USD,ETH/USD",
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_ALPACA_PAPER",
            "INGEST_SYMBOLS_ALPACA",
            "INGEST_SYMBOLS",
        ),
    )
    symbols_binance_testnet: str = Field(
        default="BTC/USDT,ETH/USDT",
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_BINANCE_TESTNET",
            "INGEST_SYMBOLS_BINANCE",
        ),
    )
    symbols_bybit_testnet: str = Field(
        default="BTC/USDT,ETH/USDT",
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_BYBIT_TESTNET",
            "INGEST_SYMBOLS_BYBIT",
        ),
    )
    symbols_okx_demo: str = Field(
        default="BTC/USDT,ETH/USDT",
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_OKX_DEMO",
            "INGEST_SYMBOLS_OKX",
        ),
    )

    def as_venue_map(self) -> dict[str, list[str]]:
        return {
            "alpaca_paper": parse_symbol_list(self.symbols_alpaca_paper),
            "binance_testnet": parse_symbol_list(self.symbols_binance_testnet),
            "bybit_testnet": parse_symbol_list(self.symbols_bybit_testnet),
            "okx_demo": parse_symbol_list(self.symbols_okx_demo),
        }

    def for_venue(self, venue: str) -> list[str]:
        mapping = self.as_venue_map()
        if venue not in mapping:
            raise ValueError(f"Unknown venue: {venue!r}")
        return mapping[venue]


def resolve_ingest_symbols(env: Mapping[str, str] | None = None) -> dict[str, list[str]]:
    """Resolve canonical ingest symbols from an environment mapping with alias fallback."""
    source = env if env is not None else os.environ

    def _pick(keys: tuple[str, ...], default: str) -> list[str]:
        for key in keys:
            val = source.get(key)
            if val is not None and val.strip():
                return parse_symbol_list(val)
        return parse_symbol_list(default)

    return {
        "alpaca_paper": _pick(
            ("INGEST_SYMBOLS_ALPACA_PAPER", "INGEST_SYMBOLS_ALPACA", "INGEST_SYMBOLS"),
            "BTC/USD,ETH/USD",
        ),
        "binance_testnet": _pick(
            ("INGEST_SYMBOLS_BINANCE_TESTNET", "INGEST_SYMBOLS_BINANCE"),
            "BTC/USDT,ETH/USDT",
        ),
        "bybit_testnet": _pick(
            ("INGEST_SYMBOLS_BYBIT_TESTNET", "INGEST_SYMBOLS_BYBIT"),
            "BTC/USDT,ETH/USDT",
        ),
        "okx_demo": _pick(
            ("INGEST_SYMBOLS_OKX_DEMO", "INGEST_SYMBOLS_OKX"),
            "BTC/USDT,ETH/USDT",
        ),
    }


def resolve_database_url(env: Mapping[str, str] | None = None) -> str:
    """Resolve DATABASE_URL with POSTGRES_DSN fallback."""
    source = env if env is not None else os.environ
    return (
        source.get("DATABASE_URL")
        or source.get("POSTGRES_DSN")
        or "postgresql://batur:batur@postgres:5432/baturtrade"
    ).strip()


def resolve_direct_url(env: Mapping[str, str] | None = None) -> str:
    """Resolve DIRECT_URL with DATABASE_URL -> POSTGRES_DSN fallback."""
    source = env if env is not None else os.environ
    return (
        source.get("DIRECT_URL")
        or source.get("DATABASE_URL")
        or source.get("POSTGRES_DSN")
        or "postgresql://batur:batur@postgres:5432/baturtrade"
    ).strip()
