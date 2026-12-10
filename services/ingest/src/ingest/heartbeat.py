"""Per-source Redis ops heartbeat writer and Supabase `showcase_heartbeats` upsert."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping

import asyncpg
import structlog
from redis.exceptions import RedisError

from common.contracts import SOURCE_TO_VENUE_MAP, Source
from ingest.config import IngestSettings
from ingest.supervisor import LaneTelemetry

logger = structlog.get_logger(__name__)

UPSERT_SHOWCASE_HEARTBEAT_SQL = """
INSERT INTO showcase_heartbeats (
    service_name, venue, status, ws_connected, last_bar_age_ms, updated_at
) VALUES (
    $1, $2, $3, $4, $5, now()
)
ON CONFLICT (service_name)
DO UPDATE SET
    venue = EXCLUDED.venue,
    status = EXCLUDED.status,
    ws_connected = EXCLUDED.ws_connected,
    last_bar_age_ms = EXCLUDED.last_bar_age_ms,
    updated_at = now();
"""


async def write_redis_heartbeats(
    redis: object,
    telemetry_by_source: Mapping[str, LaneTelemetry],
    *,
    ttl_s: int = 30,
    now_ms: int | None = None,
) -> int:
    """Write `ops:ingest:heartbeat:{source}` and `ops:ingest:last_bar_age_ms:{source}`."""
    current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    written = 0
    for source, tel in telemetry_by_source.items():
        if not tel.enabled:
            continue
        age_ms = tel.last_bar_age_ms(current_ms)
        await redis.set(f"ops:ingest:heartbeat:{source}", str(current_ms), ex=ttl_s)  # type: ignore[attr-defined]
        await redis.set(f"ops:ingest:last_bar_age_ms:{source}", str(age_ms), ex=ttl_s)  # type: ignore[attr-defined]
        written += 1

    if written > 0:
        await redis.set("ops:ingest:heartbeat", str(current_ms), ex=ttl_s)  # type: ignore[attr-defined]
    return written


async def upsert_showcase_heartbeats(
    pool: object,
    telemetry_by_source: Mapping[str, LaneTelemetry],
    *,
    now_ms: int | None = None,
) -> int:
    """Upsert `showcase_heartbeats` rows for all enabled sources."""
    current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    upserted = 0
    async with pool.acquire() as conn:  # type: ignore[attr-defined]
        for source, tel in telemetry_by_source.items():
            if not tel.enabled:
                continue
            src_enum = Source.coerce(source, "SOURCE_")
            venue = SOURCE_TO_VENUE_MAP[src_enum]
            status_val = "online" if tel.connected else "degraded"
            raw_age = tel.last_bar_age_ms(current_ms)
            age_ms = raw_age if raw_age >= 0 else None
            await conn.execute(
                UPSERT_SHOWCASE_HEARTBEAT_SQL,
                f"ingest:{source}",
                venue,
                status_val,
                tel.connected,
                age_ms,
            )
            upserted += 1
    return upserted


class HeartbeatWriter:
    """Periodically writes Redis ops heartbeats (5s) and Supabase showcase heartbeats (15s)."""

    def __init__(
        self,
        settings: IngestSettings,
        redis: object,
        pool: object,
        telemetry_by_source: Mapping[str, LaneTelemetry],
    ) -> None:
        self._settings = settings
        self._redis = redis
        self._pool = pool
        self._telemetry = telemetry_by_source

    async def run(self, stop: asyncio.Event) -> None:
        last_showcase_at = 0.0
        while not stop.is_set():
            try:
                await write_redis_heartbeats(
                    self._redis,
                    self._telemetry,
                    ttl_s=self._settings.heartbeat_ttl_s,
                )
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.warning("redis_heartbeat_write_failed", error=str(exc))

            monotonic_now = time.monotonic()
            if monotonic_now - last_showcase_at >= self._settings.showcase_heartbeat_interval_s:
                try:
                    await upsert_showcase_heartbeats(self._pool, self._telemetry)
                    last_showcase_at = monotonic_now
                except asyncio.CancelledError:
                    raise
                except (asyncpg.PostgresError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                    logger.warning("showcase_heartbeat_upsert_failed", error=str(exc))

            try:
                await asyncio.wait_for(
                    stop.wait(),
                    timeout=self._settings.heartbeat_interval_s,
                )
            except TimeoutError:
                pass
