"""Offline pytest fixtures for `services/engine` (no live brokers, DB, or Redis)."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import fakeredis.aioredis
import pytest
import pytest_asyncio

_ENGINE_SRC = Path(__file__).resolve().parents[2] / "services" / "engine" / "src"
if str(_ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(_ENGINE_SRC))

from common.leader import LeaderElector
from engine.config import EngineSettings
from engine.loop.engine import EngineLoop


class FakeDbConnection:
    """Minimal asyncpg connection mock recording queries and returning configured rows."""

    def __init__(self, pool: FakeDbPool) -> None:
        self._pool = pool

    async def execute(self, query: str, *args: Any) -> str:
        self._pool.executed.append((query, args))
        return "INSERT 0 1"

    async def fetchrow(self, query: str, *args: Any) -> Any:
        self._pool.fetched.append((query, args))
        for key, val in self._pool.fetchrow_responses.items():
            if key in query:
                return val(*args) if callable(val) else val
        return None

    async def fetch(self, query: str, *args: Any) -> list[Any]:
        self._pool.fetched.append((query, args))
        for key, val in self._pool.fetch_responses.items():
            if key in query:
                return val(*args) if callable(val) else val
        return []

    async def fetchval(self, query: str, *args: Any) -> Any:
        self._pool.fetched.append((query, args))
        return 1


class _AcquireCtx:
    def __init__(self, conn: FakeDbConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakeDbConnection:
        return self._conn

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: types.TracebackType | None,
    ) -> None:
        return None


class FakeDbPool:
    """In-memory asyncpg.Pool stand-in for offline engine tests."""

    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.fetched: list[tuple[str, tuple[Any, ...]]] = []
        self.fetchrow_responses: dict[str, Any] = {}
        self.fetch_responses: dict[str, Any] = {}

    def acquire(self) -> _AcquireCtx:
        return _AcquireCtx(FakeDbConnection(self))

    async def close(self) -> None:
        return None


@pytest_asyncio.fixture
async def fake_redis() -> fakeredis.aioredis.FakeRedis:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
def fake_db_pool() -> FakeDbPool:
    return FakeDbPool()


@pytest.fixture
def engine_settings() -> EngineSettings:
    return EngineSettings(
        trading_mode="paper",
        ops_control_token="test-ops-token",
        database_url="postgresql://batur:batur@localhost:5432/baturtrade",
        redis_url="redis://localhost:6379/0",
    )


@pytest_asyncio.fixture
async def engine_loop(
    engine_settings: EngineSettings,
    fake_redis: fakeredis.aioredis.FakeRedis,
    fake_db_pool: FakeDbPool,
) -> EngineLoop:
    leader = LeaderElector(fake_redis, key="lease:engine", ttl_ms=15_000, instance_id="test-1")
    acquired = await leader.acquire()
    assert acquired is True
    loop = EngineLoop(
        settings=engine_settings,
        redis_client=fake_redis,
        db_pool=fake_db_pool,  # type: ignore[arg-type]
        leader=leader,
    )
    await loop.ensure_consumer_groups()
    return loop
