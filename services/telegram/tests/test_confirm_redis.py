"""Tests for Redis-backed two-step confirmation with atomic Lua GETDEL."""

from __future__ import annotations

import asyncio

import fakeredis.aioredis
import pytest

from telegram_gw.confirm import consume_confirm_challenge, create_confirm_challenge


@pytest.mark.asyncio
async def test_redis_kill_confirmation_getdel(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Atomic Lua GETDEL prevents cross-user clicks and double-firing."""
    challenge = await create_confirm_challenge(
        fake_redis,
        kind="v",
        user_id=111,
        chat_id=-100999,
        venue="okx_demo",
    )

    # Another allowlisted user cannot consume or delete the key
    status_wrong, payload_wrong = await consume_confirm_challenge(
        fake_redis, nonce12=challenge.nonce12, clicking_user_id=222
    )
    assert status_wrong == "wrong_user"
    assert payload_wrong is None

    # Original user consumes atomically
    status_ok, payload_ok = await consume_confirm_challenge(
        fake_redis, nonce12=challenge.nonce12, clicking_user_id=111
    )
    assert status_ok == "ok"
    assert payload_ok is not None
    assert payload_ok.venue == "okx_demo"
    assert payload_ok.event_id == challenge.event_id

    # Second click sees expired
    status_dup, payload_dup = await consume_confirm_challenge(
        fake_redis, nonce12=challenge.nonce12, clicking_user_id=111
    )
    assert status_dup == "expired"
    assert payload_dup is None


@pytest.mark.asyncio
async def test_concurrent_confirm_double_click_executes_once(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """Concurrent clicks by the authorized user consume the Redis challenge exactly once."""
    challenge = await create_confirm_challenge(
        fake_redis, kind="k", user_id=111, chat_id=-100999
    )

    results = await asyncio.gather(
        consume_confirm_challenge(fake_redis, nonce12=challenge.nonce12, clicking_user_id=111),
        consume_confirm_challenge(fake_redis, nonce12=challenge.nonce12, clicking_user_id=111),
        consume_confirm_challenge(fake_redis, nonce12=challenge.nonce12, clicking_user_id=111),
    )
    statuses = [r[0] for r in results]
    assert statuses.count("ok") == 1
    assert statuses.count("expired") == 2
