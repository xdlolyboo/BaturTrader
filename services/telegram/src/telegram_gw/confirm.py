"""Redis-backed two-step confirmation store with atomic Lua GETDEL."""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Awaitable
from typing import Any, Literal, cast

from pydantic import BaseModel
from redis.asyncio import Redis

ConfirmAction = Literal["k", "v", "p"]
CONFIRM_TTL_SECONDS = 60

# Atomic Lua script: verifies user_id matches before deleting and returning challenge JSON.
_CONSUME_CONFIRM_LUA = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return nil
end
local data = cjson.decode(raw)
if tostring(data['user_id']) ~= ARGV[1] then
    return 'WRONG_USER'
end
redis.call('DEL', KEYS[1])
return raw
"""


class ConfirmChallenge(BaseModel):
    nonce12: str
    kind: ConfirmAction
    venue: str = ""
    user_id: int
    chat_id: int
    event_id: str
    created_at_ms: int


async def create_confirm_challenge(
    redis: Redis,
    *,
    kind: ConfirmAction,
    user_id: int,
    chat_id: int,
    venue: str = "",
    ttl_seconds: int = CONFIRM_TTL_SECONDS,
) -> ConfirmChallenge:
    """Persist a nonce-bound confirmation challenge in Redis with TTL."""
    nonce12 = secrets.token_hex(6)
    challenge = ConfirmChallenge(
        nonce12=nonce12,
        kind=kind,
        venue=venue,
        user_id=user_id,
        chat_id=chat_id,
        event_id=str(uuid.uuid4()),
        created_at_ms=int(time.time() * 1000),
    )
    key = f"tg:confirm:{nonce12}"
    await redis.set(key, challenge.model_dump_json(), ex=ttl_seconds)
    return challenge


async def consume_confirm_challenge(
    redis: Redis,
    *,
    nonce12: str,
    clicking_user_id: int,
) -> tuple[Literal["ok", "expired", "wrong_user"], ConfirmChallenge | None]:
    """Atomically verify user ownership and consume a confirmation challenge via Lua."""
    key = f"tg:confirm:{nonce12}"
    res = await cast(
        Awaitable[Any],
        redis.eval(_CONSUME_CONFIRM_LUA, 1, key, str(clicking_user_id)),
    )
    if res is None:
        return "expired", None
    if isinstance(res, bytes):
        res = res.decode("utf-8")
    if res == "WRONG_USER":
        return "wrong_user", None
    return "ok", ConfirmChallenge.model_validate_json(res)
