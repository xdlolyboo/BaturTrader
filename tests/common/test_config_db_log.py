"""Offline unit tests for common.config, common.db, and common.log."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from common.config import (
    CommonSettings,
    IngestSymbolSettings,
    resolve_database_url,
    resolve_direct_url,
    resolve_ingest_symbols,
)
from common.db import create_db_pool, is_supavisor_dsn, normalize_asyncpg_dsn
from common.log import redact_secrets_processor


def test_config_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("POSTGRES_DSN", "postgresql://user:pass@host:6543/db")
    settings = CommonSettings()
    assert settings.database_url == "postgresql://user:pass@host:6543/db"
    assert settings.postgres_dsn == "postgresql://user:pass@host:6543/db"

    monkeypatch.setenv("DATABASE_URL", "postgresql://primary:pass@host:6543/db")
    settings2 = CommonSettings()
    assert settings2.database_url == "postgresql://primary:pass@host:6543/db"

    assert resolve_database_url({"POSTGRES_DSN": "postgresql://a:b@h:5432/d"}) == "postgresql://a:b@h:5432/d"
    assert resolve_direct_url({"DIRECT_URL": "postgresql://a:b@h:5432/d"}) == "postgresql://a:b@h:5432/d"


def test_ingest_symbol_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INGEST_SYMBOLS_ALPACA", "BTC/USD")
    monkeypatch.setenv("INGEST_SYMBOLS_OKX_DEMO", "BTC/USDT,ETH/USDT,SOL/USDT")
    sym = IngestSymbolSettings()
    assert sym.for_venue("alpaca_paper") == ["BTC/USD"]
    assert sym.for_venue("okx_demo") == ["BTC/USDT", "ETH/USDT", "SOL/USDT"]

    resolved = resolve_ingest_symbols({"INGEST_SYMBOLS": "ETH/USD"})
    assert resolved["alpaca_paper"] == ["ETH/USD"]


def test_db_dsn_normalization_and_supavisor_statement_cache() -> None:
    assert (
        normalize_asyncpg_dsn("postgresql+asyncpg://u:p@aws.pooler.supabase.com:6543/postgres")
        == "postgresql://u:p@aws.pooler.supabase.com:6543/postgres"
    )
    assert is_supavisor_dsn("postgresql://u:p@aws.pooler.supabase.com:6543/postgres") is True
    assert is_supavisor_dsn("postgresql://u:p@localhost:5432/baturtrade") is False


async def test_create_db_pool_enforces_statement_cache_zero() -> None:
    with patch("common.db.asyncpg.create_pool", new_callable=AsyncMock) as mock_pool:
        await create_db_pool(
            "postgresql+asyncpg://u:p@aws.pooler.supabase.com:6543/postgres",
            statement_cache_size=100,
        )
        mock_pool.assert_awaited_once()
        args, kwargs = mock_pool.call_args
        assert args[0] == "postgresql://u:p@aws.pooler.supabase.com:6543/postgres"
        assert kwargs["statement_cache_size"] == 0


def test_log_secret_redaction() -> None:
    event = {
        "event": "connecting",
        "api_key": "secret-key-123",
        "nested": {"passphrase": "my-pass", "authorization": "Bearer abcdef12345"},
        "msg": "Header Authorization: Bearer xyz987 and dsn postgresql://user:supersecret@host:5432/db",
    }
    redacted = redact_secrets_processor(None, "info", event)
    dumped = json.dumps(redacted)
    assert "secret-key-123" not in dumped
    assert "my-pass" not in dumped
    assert "abcdef12345" not in dumped
    assert "xyz987" not in dumped
    assert "supersecret" not in dumped
    assert redacted["api_key"] == "[REDACTED]"
