"""Pydantic BaseSettings configuration for the BaturTrade sentiment service."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_OPENROUTER_MODELS = (
    "openrouter/free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free"
)

SERVICE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = SERVICE_ROOT / "config"
DEFAULT_PROMPTS_DIR = SERVICE_ROOT / "prompts"


def get_secret_value(value: SecretStr | str | None) -> str:
    """Safely extract plaintext string from a SecretStr or raw string."""
    if value is None:
        return ""
    if isinstance(value, SecretStr):
        return value.get_secret_value().strip()
    return str(value).strip()


class SentimentSettings(BaseSettings):
    """Runtime settings for services/sentiment (dark by default, zero venue keys)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    environment: str = Field(
        default="local",
        validation_alias=AliasChoices("ENVIRONMENT", "ENV"),
    )
    service_name: str = Field(default="sentiment", validation_alias="SERVICE_NAME")
    trading_mode: str = Field(default="paper", validation_alias="TRADING_MODE")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    # Master switch: stays false (dark standby) until Phase 5
    sentiment_enabled: bool = Field(default=False, validation_alias="SENTIMENT_ENABLED")

    # Infrastructure connections (canonical DATABASE_URL with POSTGRES_DSN alias)
    database_url: str = Field(
        default="postgresql://batur:batur@postgres:5432/baturtrade",
        validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_DSN"),
    )
    redis_url: str = Field(
        default="redis://redis:6379/0",
        validation_alias="REDIS_URL",
    )
    leader_lease_ttl_ms: int = Field(
        default=15000,
        ge=3000,
        le=60000,
        validation_alias="LEADER_LEASE_TTL_MS",
    )

    # Admin HTTP & docs
    ops_control_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="OPS_CONTROL_TOKEN",
    )
    sentiment_docs_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("SENTIMENT_DOCS_ENABLED", "DOCS_ENABLED"),
    )

    # Source adapters (free RSS enabled by default; CryptoPanic/Reddit/Twitter off by default)
    sentiment_rss_enabled: bool = Field(default=True, validation_alias="SENTIMENT_RSS_ENABLED")
    sentiment_rss_poll_interval_sec: int = Field(
        default=60,
        ge=10,
        validation_alias="SENTIMENT_RSS_POLL_INTERVAL_SEC",
    )
    sentiment_cryptopanic_enabled: bool = Field(
        default=False,
        validation_alias="SENTIMENT_CRYPTOPANIC_ENABLED",
    )
    cryptopanic_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="CRYPTOPANIC_API_KEY",
    )
    sentiment_cryptopanic_base_url: str = Field(
        default="https://cryptopanic.com/api/v1/posts/",
        validation_alias="SENTIMENT_CRYPTOPANIC_BASE_URL",
    )
    sentiment_reddit_enabled: bool = Field(
        default=False,
        validation_alias="SENTIMENT_REDDIT_ENABLED",
    )
    reddit_client_id: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="REDDIT_CLIENT_ID",
    )
    reddit_client_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="REDDIT_CLIENT_SECRET",
    )
    reddit_user_agent: str = Field(
        default="baturtrade-sentiment/0.1",
        validation_alias="REDDIT_USER_AGENT",
    )
    sentiment_twitter_enabled: bool = Field(
        default=False,
        validation_alias="SENTIMENT_TWITTER_ENABLED",
    )
    twitter_bearer_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="TWITTER_BEARER_TOKEN",
    )
    sentiment_twitter_min_followers: int = Field(
        default=10_000,
        ge=0,
        validation_alias="SENTIMENT_TWITTER_MIN_FOLLOWERS",
    )

    # Tier 1 CryptoBERT inference
    sentiment_bert_backend: Literal["onnx_int8", "hf_endpoint", "hf_pipeline"] = Field(
        default="onnx_int8",
        validation_alias="SENTIMENT_BERT_BACKEND",
    )
    sentiment_bert_model_path: str = Field(
        default="/opt/models/cryptobert-onnx-int8",
        validation_alias="SENTIMENT_BERT_MODEL_PATH",
    )
    sentiment_bert_queue_max: int = Field(
        default=256,
        ge=8,
        validation_alias="SENTIMENT_BERT_QUEUE_MAX",
    )
    sentiment_ort_intra_threads: int = Field(
        default=2,
        ge=1,
        le=16,
        validation_alias="SENTIMENT_ORT_INTRA_THREADS",
    )
    hf_api_token: SecretStr = Field(default=SecretStr(""), validation_alias="HF_API_TOKEN")
    sentiment_hf_endpoint_url: str = Field(
        default="",
        validation_alias="SENTIMENT_HF_ENDPOINT_URL",
    )

    # Symbol normalization & quote-family expansion
    sentiment_expand_quote_family: bool = Field(
        default=True,
        validation_alias="SENTIMENT_EXPAND_QUOTE_FAMILY",
    )

    # Spike gate & publish thresholds
    sentiment_min_abs_polarity: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        validation_alias="SENTIMENT_MIN_ABS_POLARITY",
    )
    sentiment_llm_polarity_threshold: float = Field(
        default=0.70,
        ge=0.0,
        le=1.0,
        validation_alias="SENTIMENT_LLM_POLARITY_THRESHOLD",
    )
    sentiment_volume_window_sec: int = Field(
        default=300,
        ge=10,
        validation_alias="SENTIMENT_VOLUME_WINDOW_SEC",
    )
    sentiment_volume_spike_n: int = Field(
        default=5,
        ge=1,
        validation_alias="SENTIMENT_VOLUME_SPIKE_N",
    )
    sentiment_spike_fail_open: bool = Field(
        default=True,
        validation_alias="SENTIMENT_SPIKE_FAIL_OPEN",
    )
    sentiment_always_verify_sources: str = Field(
        default="",
        validation_alias="SENTIMENT_ALWAYS_VERIFY_SOURCES",
    )
    sentiment_symbol_cooldown_sec: int = Field(
        default=300,
        ge=0,
        validation_alias="SENTIMENT_SYMBOL_COOLDOWN_SEC",
    )
    sentiment_stale_news_sec: int = Field(
        default=21600,
        ge=60,
        validation_alias="SENTIMENT_STALE_NEWS_SEC",
    )

    # Tier 2 LLM verification (OpenRouter primary free chain + OpenAI/Anthropic/local fallback)
    sentiment_llm_provider: Literal["openrouter", "openai", "anthropic", "local"] = Field(
        default="openrouter",
        validation_alias="SENTIMENT_LLM_PROVIDER",
    )
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        validation_alias="OPENROUTER_BASE_URL",
    )
    openrouter_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="OPENROUTER_API_KEY",
    )
    openrouter_models: str = Field(
        default=DEFAULT_OPENROUTER_MODELS,
        validation_alias="OPENROUTER_MODELS",
    )
    max_llm_requests_per_run: int = Field(
        default=40,
        ge=1,
        validation_alias="MAX_LLM_REQUESTS_PER_RUN",
    )
    openai_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="OPENAI_API_KEY")
    anthropic_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="ANTHROPIC_API_KEY",
    )
    sentiment_local_llm_base_url: str = Field(
        default="",
        validation_alias="SENTIMENT_LOCAL_LLM_BASE_URL",
    )
    sentiment_llm_model: str = Field(
        default="gpt-4o-mini",
        validation_alias="SENTIMENT_LLM_MODEL",
    )
    sentiment_llm_daily_budget_usd: Decimal = Field(
        default=Decimal("5.00"),
        ge=Decimal(0),
        validation_alias="SENTIMENT_LLM_DAILY_BUDGET_USD",
    )
    sentiment_llm_daily_token_cap: int = Field(
        default=500_000,
        ge=0,
        validation_alias="SENTIMENT_LLM_DAILY_TOKEN_CAP",
    )
    sentiment_llm_cache_ttl_sec: int = Field(
        default=86400,
        ge=60,
        validation_alias="SENTIMENT_LLM_CACHE_TTL_SEC",
    )
    sentiment_llm_breaker_failures: int = Field(
        default=5,
        ge=1,
        validation_alias="SENTIMENT_LLM_BREAKER_FAILURES",
    )
    sentiment_llm_breaker_reset_sec: int = Field(
        default=60,
        ge=1,
        validation_alias="SENTIMENT_LLM_BREAKER_RESET_SEC",
    )

    @field_validator("trading_mode")
    @classmethod
    def _normalize_trading_mode(cls, v: str) -> str:
        return v.strip().lower()

    @property
    def postgres_dsn(self) -> str:
        """Backward-compatible alias for database_url."""
        return self.database_url

    @property
    def openrouter_model_list(self) -> list[str]:
        """Ordered list of OpenRouter fallback models."""
        return [m.strip() for m in self.openrouter_models.split(",") if m.strip()]

    @property
    def always_verify_source_set(self) -> frozenset[str]:
        """Sources that always require Tier 2 LLM verification."""
        return frozenset(
            s.strip().lower() for s in self.sentiment_always_verify_sources.split(",") if s.strip()
        )


def get_settings() -> SentimentSettings:
    """Instantiate SentimentSettings from environment and .env."""
    return SentimentSettings()
