"""Asyncpg repository for `sentiment_scores` with transient-outage spill buffer."""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any

import asyncpg
import structlog

from common.contracts import SentimentScoreEvent, SuggestedAction

logger = structlog.get_logger(__name__)

_UPSERT_SQL = """
INSERT INTO sentiment_scores (
    event_id,
    source_id,
    symbol,
    raw_score,
    legit_flag,
    legitimacy_score,
    urgency_weight,
    llm_verified,
    suggested_action,
    headline,
    ts
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
ON CONFLICT (source_id, symbol, ts) DO UPDATE SET
    event_id = EXCLUDED.event_id,
    raw_score = EXCLUDED.raw_score,
    legit_flag = EXCLUDED.legit_flag,
    legitimacy_score = EXCLUDED.legitimacy_score,
    urgency_weight = EXCLUDED.urgency_weight,
    llm_verified = EXCLUDED.llm_verified,
    suggested_action = EXCLUDED.suggested_action,
    headline = EXCLUDED.headline
"""

_SELECT_RECENT_SQL = """
SELECT
    event_id::text,
    source_id,
    symbol,
    raw_score,
    legit_flag,
    COALESCE(legitimacy_score, 0.0) AS legitimacy_score,
    COALESCE(urgency_weight, 0.0) AS urgency_weight,
    COALESCE(llm_verified, FALSE) AS llm_verified,
    COALESCE(suggested_action, 'NONE') AS suggested_action,
    COALESCE(headline, '') AS headline,
    ts
FROM sentiment_scores
ORDER BY ts DESC
LIMIT $1
"""


class SentimentRepo:
    """Asyncpg writer and reader for the v1 `sentiment_scores` table."""

    def __init__(
        self,
        pool: asyncpg.Pool | None,
        *,
        spill_maxlen: int = 1000,
        retry_delays: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0),
    ) -> None:
        self.pool = pool
        self.retry_delays = retry_delays
        self._spill: deque[tuple[SentimentScoreEvent, datetime]] = deque(maxlen=spill_maxlen)

    @property
    def spill_count(self) -> int:
        return len(self._spill)

    async def _write_row(self, event: SentimentScoreEvent, ts: datetime) -> None:
        assert self.pool is not None
        ts_utc = ts.astimezone(UTC) if ts.tzinfo else ts.replace(tzinfo=UTC)
        async with self.pool.acquire() as conn:
            await conn.execute(
                _UPSERT_SQL,
                uuid.UUID(event.event_id),
                event.source_id,
                event.symbol,
                float(event.raw_score),
                bool(event.legit_flag),
                float(event.legitimacy_score),
                float(event.urgency_weight),
                bool(event.llm_verified),
                event.suggested_action.name,
                event.headline,
                ts_utc,
            )

    async def upsert_sentiment_score(
        self,
        event: SentimentScoreEvent,
        published_at: datetime | None = None,
    ) -> bool:
        """Persist a SentimentScoreEvent idempotently; spill to bounded deque on outage."""
        ts = published_at or datetime.fromtimestamp(event.timestamp_ms / 1000.0, tz=UTC)
        if self.pool is None:
            self._spill.append((event, ts))
            return False

        attempts = (0.0, *self.retry_delays)
        for idx, delay in enumerate(attempts):
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                await self._write_row(event, ts)
                return True
            except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
                if idx == len(attempts) - 1:
                    logger.warning(
                        "sentiment_db_upsert_spilled",
                        source_id=event.source_id,
                        symbol=event.symbol,
                        error=str(exc),
                    )
                    self._spill.append((event, ts))
                    return False
        return False

    async def drain_spill(self) -> int:
        """Attempt to flush any spilled rows back to Postgres."""
        if self.pool is None or not self._spill:
            return 0
        drained = 0
        while self._spill:
            event, ts = self._spill[0]
            try:
                await self._write_row(event, ts)
                self._spill.popleft()
                drained += 1
            except (asyncpg.PostgresError, OSError, TimeoutError):
                break
        return drained

    async def fetch_recent_scores(self, limit: int = 20) -> list[SentimentScoreEvent]:
        """Fetch recent `sentiment_scores` rows for admin inspection."""
        if self.pool is None:
            return []
        bounded = max(1, min(100, limit))
        async with self.pool.acquire() as conn:
            rows: list[Any] = await conn.fetch(_SELECT_RECENT_SQL, bounded)
        events: list[SentimentScoreEvent] = []
        for row in rows:
            ts: datetime = row["ts"]
            ts_ms = max(1, int(ts.timestamp() * 1000))
            action = SuggestedAction.coerce(row["suggested_action"], "SUGGESTED_ACTION_")
            events.append(
                SentimentScoreEvent(
                    event_id=row["event_id"],
                    source_id=row["source_id"],
                    symbol=row["symbol"],
                    timestamp_ms=ts_ms,
                    headline=row["headline"][:500],
                    raw_score=float(row["raw_score"]),
                    legit_flag=bool(row["legit_flag"]),
                    legitimacy_score=float(row["legitimacy_score"]),
                    urgency_weight=float(row["urgency_weight"]),
                    llm_verified=bool(row["llm_verified"]),
                    suggested_action=action,
                )
            )
        return events
