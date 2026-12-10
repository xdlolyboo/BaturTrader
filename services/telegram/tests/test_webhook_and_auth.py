"""Tests for webhook secret token auth, update_id dedup, allowlist silent drop, and rate limit."""

from __future__ import annotations

from types import SimpleNamespace

import fakeredis.aioredis
import httpx
import pytest
from aiogram.types import Update
from fastapi import FastAPI, Response
from pydantic import SecretStr
from tg_test_helpers import make_settings

from telegram_gw.auth import check_update_authorized
from telegram_gw.main import create_app
from telegram_gw.ratelimit import check_rate_limit
from telegram_gw.webhook import create_webhook_router


def _build_message_update(
    *,
    update_id: int,
    user_id: int,
    chat_id: int,
    chat_type: str = "supergroup",
    text: str = "/status",
) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 1772668800,
            "chat": {"id": chat_id, "type": chat_type},
            "from": {"id": user_id, "is_bot": False, "first_name": "Tester"},
            "text": text,
        },
    }


@pytest.mark.asyncio
async def test_webhook_secret_token_auth_and_update_dedup(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Verify constant-time secret header check, silent drop on unauth, and update_id dedup."""
    app = FastAPI()
    app.include_router(create_webhook_router())
    spawned: list[object] = []

    app.state.ctx = SimpleNamespace(
        settings=SimpleNamespace(
            telegram_webhook_secret=SecretStr("correct-webhook-secret"),
            allowed_user_ids={111},
            telegram_chat_id=-100999,
            telegram_allow_private_dm=True,
        ),
        redis=fake_redis,
        bot=SimpleNamespace(),
        dp=SimpleNamespace(feed_update=lambda *a, **kw: None),
        spawn=lambda coro: spawned.append(coro),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Missing / invalid secret header -> 401 before JSON parse or Redis
        r_missing = await client.post("/telegram/webhook", content=b"{not-json")
        assert r_missing.status_code == 401
        r_bad = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
            json={"update_id": 1001},
        )
        assert r_bad.status_code == 401
        assert len(spawned) == 0

        # 2. Valid secret + unauthorized user -> 200 OK silent drop, 0 tasks spawned
        r_unauth = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "correct-webhook-secret"},
            json=_build_message_update(
                update_id=1002, user_id=999999, chat_id=-100999, text="/kill"
            ),
        )
        assert r_unauth.status_code == 200
        assert r_unauth.json() == {"ok": True}
        assert len(spawned) == 0

        # 3. Valid secret + allowlisted user -> 200 OK + 1 task spawned
        payload_ok = _build_message_update(update_id=1003, user_id=111, chat_id=-100999)
        r_ok = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "correct-webhook-secret"},
            json=payload_ok,
        )
        assert r_ok.status_code == 200
        assert r_ok.json() == {"ok": True}
        assert len(spawned) == 1

        # 4. Duplicate update_id -> 200 OK deduped, no second task spawned
        r_dup = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "correct-webhook-secret"},
            json=payload_ok,
        )
        assert r_dup.status_code == 200
        assert r_dup.json() == {"ok": True, "deduped": True}
        assert len(spawned) == 1


@pytest.mark.usefixtures("clean_broker_env")
def test_auth_private_dm_and_wrong_group_chat() -> None:
    """Verify private DM toggle and rejection of allowlisted user in wrong group chat."""
    settings_dm_on = make_settings(TELEGRAM_ALLOW_PRIVATE_DM=True)
    dm_update = Update.model_validate(
        _build_message_update(update_id=1, user_id=111, chat_id=111, chat_type="private")
    )
    assert check_update_authorized(dm_update, settings_dm_on) is True

    settings_dm_off = make_settings(TELEGRAM_ALLOW_PRIVATE_DM=False)
    assert check_update_authorized(dm_update, settings_dm_off) is False

    wrong_group = Update.model_validate(
        _build_message_update(update_id=2, user_id=111, chat_id=-100888, chat_type="supergroup")
    )
    assert check_update_authorized(wrong_group, settings_dm_on) is False


@pytest.mark.asyncio
async def test_redis_rate_limit_five_per_minute(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """1..5 allowed, 6 warns once, 7+ dropped silently."""
    results = [await check_rate_limit(fake_redis, user_id=111) for _ in range(8)]
    assert results[:5] == ["allow"] * 5
    assert results[5] == "warn_once"
    assert results[6:] == ["drop", "drop"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("clean_broker_env")
async def test_healthz_and_readyz_endpoints(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Verify /healthz returns 200 and /readyz reports Redis + lease state."""
    app = create_app()
    app.state.ctx = SimpleNamespace(
        settings=make_settings(),
        redis=fake_redis,
        lease=SimpleNamespace(is_held=True),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        hz = await client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json() == {"status": "ok"}

        rz = await client.get("/readyz")
        assert rz.status_code == 200
        assert rz.json() == {
            "status": "ready",
            "redis": True,
            "is_leader": True,
            "mode": "polling",
        }

        # Docs disabled in production app
        docs = await client.get("/docs")
        assert docs.status_code == 404

    # Degraded Redis -> 503
    class BrokenRedis:
        async def ping(self) -> bool:
            raise OSError("redis down")

    app.state.ctx = SimpleNamespace(
        settings=make_settings(),
        redis=BrokenRedis(),
        lease=SimpleNamespace(is_held=False),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        rz_down = await client.get("/readyz")
        assert rz_down.status_code == 503
        assert rz_down.json()["status"] == "degraded"
        assert isinstance(Response(), Response)
