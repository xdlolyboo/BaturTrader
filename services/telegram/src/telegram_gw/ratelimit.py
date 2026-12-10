"""Redis-backed fixed-window per-user rate limiter."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, Literal, cast

from redis.asyncio import Redis

_RATE_LIMIT_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return current
"""


async def check_rate_limit(
    redis: Redis,
    user_id: int,
    max_requests: int = 5,
    window_seconds: int = 60,
) -> Literal["allow", "warn_once", "drop"]:
    """Allow up to `max_requests` per `window_seconds`; warn once on `max_requests + 1`."""
    key = f"tg:ratelimit:{user_id}"
    raw_count = await cast(
        Awaitable[Any],
        redis.eval(_RATE_LIMIT_LUA, 1, key, str(window_seconds)),
    )
    count = int(raw_count)
    if count <= max_requests:
        return "allow"
    if count == max_requests + 1:
        return "warn_once"
    return "drop"
