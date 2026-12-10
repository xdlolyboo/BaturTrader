"""Market data ingestion service configuration with canonical env names and aliases."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import NoDecode

from common.config import CommonSettings, parse_symbol_list
from common.paper_gate import assert_paper_trading_mode, assert_url_allowed


def _coerce_csv_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return parse_symbol_list(value)
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    raise TypeError(f"Expected comma-separated string or sequence, got {type(value).__name__}")


class IngestSettings(CommonSettings):
    """Configuration for `services/ingest` extending `common.config.CommonSettings`."""

    service_name: str = Field(default="ingest", validation_alias="SERVICE_NAME")
    public_base_url: str = Field(
        default="http://ingest:8080",
        validation_alias="PUBLIC_BASE_URL",
    )

    # Canonical venue-suffixed symbol lists (§5.1) + compatibility aliases
    symbols_alpaca_paper: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTC/USD", "ETH/USD"],
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_ALPACA_PAPER",
            "INGEST_SYMBOLS_ALPACA",
            "INGEST_SYMBOLS",
        ),
    )
    symbols_binance_testnet: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTC/USDT", "ETH/USDT"],
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_BINANCE_TESTNET",
            "INGEST_SYMBOLS_BINANCE",
        ),
    )
    symbols_bybit_testnet: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTC/USDT", "ETH/USDT"],
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_BYBIT_TESTNET",
            "INGEST_SYMBOLS_BYBIT",
        ),
    )
    symbols_okx_demo: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTC/USDT", "ETH/USDT"],
        validation_alias=AliasChoices(
            "INGEST_SYMBOLS_OKX_DEMO",
            "INGEST_SYMBOLS_OKX",
        ),
    )
    channels_alpaca: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["trades", "quotes", "bars"],
        validation_alias="INGEST_CHANNELS_ALPACA",
    )

    # Alpaca market data (data-only usage in ingest)
    alpaca_api_key: str = Field(default="", validation_alias="ALPACA_API_KEY")
    alpaca_api_secret: str = Field(default="", validation_alias="ALPACA_API_SECRET")
    alpaca_is_paper: bool = Field(default=True, validation_alias="ALPACA_IS_PAPER")
    alpaca_data_wss_url: str = Field(
        default="wss://stream.data.alpaca.markets/v1beta3/crypto/us",
        validation_alias="ALPACA_DATA_WSS_URL",
    )
    alpaca_data_rest_url: str = Field(
        default="https://data.alpaca.markets/v1beta3/crypto/us",
        validation_alias="ALPACA_DATA_REST_URL",
    )

    # Binance Spot Testnet (unsigned public endpoints only)
    binance_rest_url: str = Field(
        default="https://testnet.binance.vision/api",
        validation_alias="BINANCE_REST_URL",
    )
    binance_ws_url: str = Field(
        default="wss://stream.testnet.binance.vision/ws",
        validation_alias="BINANCE_WS_URL",
    )

    # Bybit V5 Testnet Spot (unsigned public endpoints only)
    bybit_rest_url: str = Field(
        default="https://api-testnet.bybit.com",
        validation_alias="BYBIT_REST_URL",
    )
    bybit_ws_public_url: str = Field(
        default="wss://stream-testnet.bybit.com/v5/public/spot",
        validation_alias="BYBIT_WS_PUBLIC_URL",
    )

    # OKX Demo Public + Business WS (candle1m on business WS; unsigned public GETs only)
    okx_rest_url: str = Field(
        default="https://openapi.okx.com",
        validation_alias="OKX_REST_URL",
    )
    okx_ws_public_url: str = Field(
        default="wss://wspap.okx.com:8443/ws/v5/public",
        validation_alias="OKX_WS_PUBLIC_URL",
    )
    okx_ws_business_url: str = Field(
        default="wss://wspap.okx.com:8443/ws/v5/business",
        validation_alias="OKX_WS_BUSINESS_URL",
    )

    # CoinGecko (off-bus macro metadata)
    coingecko_api_key: str = Field(default="", validation_alias="COINGECKO_API_KEY")
    coingecko_api_base: str = Field(
        default="https://api.coingecko.com/api/v3",
        validation_alias="COINGECKO_API_BASE",
    )
    coingecko_poll_seconds: float = Field(
        default=900.0,
        gt=0.0,
        validation_alias="COINGECKO_POLL_SECONDS",
    )

    # Bounded queue, batch flush, and heartbeat tuning
    bar_queue_size: int = Field(default=2048, ge=1, validation_alias="INGEST_BAR_QUEUE_SIZE")
    outbox_queue_size: int = Field(default=4096, ge=1, validation_alias="INGEST_OUTBOX_QUEUE_SIZE")
    tick_queue_size: int = Field(default=4096, ge=1, validation_alias="INGEST_TICK_QUEUE_SIZE")
    flush_ms: int = Field(default=100, ge=1, validation_alias="INGEST_FLUSH_MS")
    flush_size: int = Field(default=250, ge=1, validation_alias="INGEST_FLUSH_SIZE")
    ws_pause_budget_s: float = Field(
        default=30.0,
        gt=0.0,
        validation_alias="INGEST_WS_PAUSE_BUDGET_S",
    )
    outbox_pause_budget_s: float = Field(
        default=15.0,
        gt=0.0,
        validation_alias="INGEST_OUTBOX_PAUSE_BUDGET_S",
    )
    stream_maxlen: int = Field(default=25000, ge=100, validation_alias="INGEST_STREAM_MAXLEN")
    heartbeat_interval_s: float = Field(
        default=5.0,
        gt=0.0,
        validation_alias="INGEST_HEARTBEAT_INTERVAL_S",
    )
    heartbeat_ttl_s: int = Field(default=30, ge=5, validation_alias="INGEST_HEARTBEAT_TTL_S")
    showcase_heartbeat_interval_s: float = Field(
        default=15.0,
        gt=0.0,
        validation_alias="INGEST_SHOWCASE_HEARTBEAT_INTERVAL_S",
    )

    @field_validator(
        "symbols_alpaca_paper",
        "symbols_binance_testnet",
        "symbols_bybit_testnet",
        "symbols_okx_demo",
        "channels_alpaca",
        mode="before",
    )
    @classmethod
    def _parse_csv_fields(cls, value: Any) -> list[str]:
        return _coerce_csv_list(value)

    def symbols_by_source(self) -> dict[str, list[str]]:
        return {
            "ALPACA": list(self.symbols_alpaca_paper),
            "BINANCE": list(self.symbols_binance_testnet),
            "BYBIT": list(self.symbols_bybit_testnet),
            "OKX": list(self.symbols_okx_demo),
        }

    def validate_boot(self) -> None:
        """Fail closed on non-paper mode, empty universe, missing store DSNs, or live URLs."""
        assert_paper_trading_mode(self.trading_mode)
        if not any(self.symbols_by_source().values()):
            raise RuntimeError("all INGEST_SYMBOLS_* lists are empty; refusing to start")
        if not self.database_url or not self.redis_url:
            raise RuntimeError("DATABASE_URL and REDIS_URL are required")

        url_checks = (
            ("ALPACA", self.alpaca_data_wss_url, self.symbols_alpaca_paper),
            ("ALPACA", self.alpaca_data_rest_url, self.symbols_alpaca_paper),
            ("BINANCE", self.binance_ws_url, self.symbols_binance_testnet),
            ("BINANCE", self.binance_rest_url, self.symbols_binance_testnet),
            ("BYBIT", self.bybit_ws_public_url, self.symbols_bybit_testnet),
            ("BYBIT", self.bybit_rest_url, self.symbols_bybit_testnet),
            ("OKX", self.okx_ws_business_url, self.symbols_okx_demo),
            ("OKX", self.okx_ws_public_url, self.symbols_okx_demo),
            ("OKX", self.okx_rest_url, self.symbols_okx_demo),
        )
        for target, url, syms in url_checks:
            if syms:
                assert_url_allowed(url, target, trading_mode=self.trading_mode)
        if self.coingecko_api_base:
            assert_url_allowed(
                self.coingecko_api_base,
                "COINGECKO",
                trading_mode=self.trading_mode,
            )
