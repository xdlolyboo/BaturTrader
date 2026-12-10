"""Shared offline pytest fixtures for telegram_gw tests."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Coroutine
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fakeredis.aioredis
import httpx
import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent)
_TELEGRAM_SRC = str(Path(__file__).resolve().parents[1] / "src")
for _p in (_TESTS_DIR, _TELEGRAM_SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tg_test_helpers import DummyBot, make_settings

from telegram_gw.engine import EngineClient
from telegram_gw.executors import ExecutorClientPool


@pytest.fixture
def clean_broker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove broker secrets and legacy env vars from os.environ for isolated tests."""
    for key in (
        "EXECUTOR_ADMIN_URL",
        "TRADING_MODE",
        "ALPACA_IS_PAPER",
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
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
async def fake_redis() -> AsyncIterator[fakeredis.aioredis.FakeRedis]:
    """Provide an isolated fakeredis client with Lua scripting enabled."""
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield redis
    await redis.aclose()


@pytest.fixture
async def gateway_ctx(
    clean_broker_env: None,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> AsyncIterator[SimpleNamespace]:
    """Provide a complete gateway AppState-compatible context with DummyBot and httpx client."""
    settings = make_settings()
    bot = DummyBot()
    http_client = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {settings.ops_control_token.get_secret_value()}"}
    )
    executors = ExecutorClientPool(settings.executor_admin_url_map, http_client)
    engine = EngineClient(settings.engine_health_url, http_client)
    bg_tasks: set[asyncio.Task[Any]] = set()

    def spawn(coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)
        return task

    ctx = SimpleNamespace(
        settings=settings,
        redis=fake_redis,
        http_client=http_client,
        executors=executors,
        engine=engine,
        bot=bot,
        lease=SimpleNamespace(is_held=True, instance_id="test-inst-1", lease_key="lease:telegram"),
        bg_tasks=bg_tasks,
        spawn=spawn,
    )
    yield ctx
    if bg_tasks:
        await asyncio.gather(*bg_tasks, return_exceptions=True)
    await http_client.aclose()
