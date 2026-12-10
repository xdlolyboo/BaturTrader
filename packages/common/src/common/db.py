"""Async PostgreSQL / Supabase Supavisor connection pool helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import asyncpg


def normalize_asyncpg_dsn(dsn: str) -> str:
    """Normalize SQLAlchemy/Postgres DSNs for direct asyncpg usage (strip +asyncpg)."""
    text = dsn.strip()
    if text.startswith("postgresql+asyncpg://"):
        return "postgresql://" + text.removeprefix("postgresql+asyncpg://")
    if text.startswith("postgres+asyncpg://"):
        return "postgresql://" + text.removeprefix("postgres+asyncpg://")
    if text.startswith("postgres://"):
        return "postgresql://" + text.removeprefix("postgres://")
    return text


def normalize_sqlalchemy_async_dsn(dsn: str) -> str:
    """Normalize Postgres DSNs to SQLAlchemy asyncpg driver scheme."""
    text = dsn.strip()
    if text.startswith("postgresql+asyncpg://"):
        return text
    if text.startswith("postgres+asyncpg://"):
        return "postgresql+asyncpg://" + text.removeprefix("postgres+asyncpg://")
    if text.startswith("postgresql://"):
        return "postgresql+asyncpg://" + text.removeprefix("postgresql://")
    if text.startswith("postgres://"):
        return "postgresql+asyncpg://" + text.removeprefix("postgres://")
    return text


def is_supavisor_dsn(dsn: str) -> bool:
    """Detect Supabase Supavisor transaction pooler (:6543 or pooler host)."""
    parsed = urlparse(normalize_asyncpg_dsn(dsn))
    host = (parsed.hostname or "").lower()
    return parsed.port == 6543 or "pooler.supabase.com" in host


async def create_db_pool(
    dsn: str,
    *,
    min_size: int = 1,
    max_size: int = 5,
    statement_cache_size: int = 0,
    **kwargs: Any,
) -> asyncpg.Pool:
    """Create an asyncpg connection pool enforcing statement_cache_size=0 for Supavisor (:6543)."""
    norm_dsn = normalize_asyncpg_dsn(dsn)
    effective_cache_size = 0 if is_supavisor_dsn(norm_dsn) else statement_cache_size
    kwargs.pop("statement_cache_size", None)
    return await asyncpg.create_pool(
        norm_dsn,
        min_size=min_size,
        max_size=max_size,
        statement_cache_size=effective_cache_size,
        **kwargs,
    )
