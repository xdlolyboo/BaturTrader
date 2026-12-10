"""Redis-backed deduplication and digest/command marker helpers."""

from __future__ import annotations

from redis.asyncio import Redis

DEDUP_TTL_SECONDS = 86400
DIGEST_TTL_SECONDS = 172800


async def claim_update_id(
    redis: Redis,
    update_id: int,
    ttl_seconds: int = DEDUP_TTL_SECONDS,
) -> bool:
    """Atomically claim a Telegram update_id via Redis SET NX EX."""
    key = f"tg:dedupe:update:{update_id}"
    claimed = await redis.set(key, "1", nx=True, ex=ttl_seconds)
    return bool(claimed)


async def claim_notification_event(
    redis: Redis,
    event_id: str,
    ttl_seconds: int = DEDUP_TTL_SECONDS,
) -> bool:
    """Atomically claim a NotificationEvent / SentimentScoreEvent by event_id."""
    key = f"tg:dedupe:notify:{event_id}"
    claimed = await redis.set(key, "1", nx=True, ex=ttl_seconds)
    return bool(claimed)


async def claim_fill_alert(
    redis: Redis,
    venue: str,
    client_order_id: str,
    exec_id: str,
    status: str,
    ttl_seconds: int = DEDUP_TTL_SECONDS,
) -> bool:
    """Atomically claim a fill alert across notifications.outbound and orders.reports."""
    norm_venue = venue.strip().lower() or "unknown"
    norm_coid = client_order_id.strip() or "none"
    norm_exec = exec_id.strip() or "none"
    norm_status = status.strip().upper() or "FILLED"
    key = f"tg:dedupe:fill:{norm_venue}:{norm_coid}:{norm_exec}:{norm_status}"
    claimed = await redis.set(key, "1", nx=True, ex=ttl_seconds)
    return bool(claimed)


async def mark_recent_operator_command(
    redis: Redis,
    command: str,
    ttl_seconds: int = 60,
) -> None:
    """Record a recent operator command so duplicate Agent 3 SYSTEM acks are suppressed."""
    key = f"tg:recent_cmd:{command.strip().upper()}"
    await redis.set(key, "1", ex=ttl_seconds)


async def is_recent_operator_command(redis: Redis, command: str) -> bool:
    """Return True if an operator issued `command` within the recent suppression window."""
    key = f"tg:recent_cmd:{command.strip().upper()}"
    return bool(await redis.exists(key))


async def claim_daily_digest(
    redis: Redis,
    utc_date: str,
    ttl_seconds: int = DIGEST_TTL_SECONDS,
) -> bool:
    """Claim the daily digest slot for a UTC YYYY-MM-DD date."""
    key = f"tg:digest:sent:{utc_date}"
    claimed = await redis.set(key, "1", nx=True, ex=ttl_seconds)
    return bool(claimed)
