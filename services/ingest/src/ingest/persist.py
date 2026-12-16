"""Per-source isolated Postgres batch flusher and Redis Streams outbox."""

from __future__ import annotations

import asyncio
import random
import time
from datetime import UTC, datetime

import asyncpg
import structlog
from redis.exceptions import RedisError

from common.bus import publish_envelope
from ingest.config import IngestSettings
from ingest.models import CanonicalBar
from ingest.supervisor import LaneTelemetry

logger = structlog.get_logger(__name__)

UPSERT_BAR_SQL = """
INSERT INTO market_candles (
    ts, symbol, timeframe, open, high, low, close, volume, vwap, exchange, source, event_id
) VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12
)
ON CONFLICT (symbol, timeframe, ts, source)
DO UPDATE SET
    open = EXCLUDED.open,
    high = EXCLUDED.high,
    low = EXCLUDED.low,
    close = EXCLUDED.close,
    volume = EXCLUDED.volume,
    vwap = COALESCE(EXCLUDED.vwap, market_candles.vwap),
    exchange = EXCLUDED.exchange,
    event_id = COALESCE(market_candles.event_id, EXCLUDED.event_id)
RETURNING (xmax = 0) AS inserted;
"""

UPSERT_BARS_BATCH_SQL = """
INSERT INTO market_candles (
    ts, symbol, timeframe, open, high, low, close, volume, vwap, exchange, source, event_id
)
SELECT *
FROM unnest(
    $1::timestamptz[],
    $2::text[],
    $3::text[],
    $4::numeric[],
    $5::numeric[],
    $6::numeric[],
    $7::numeric[],
    $8::numeric[],
    $9::numeric[],
    $10::text[],
    $11::text[],
    $12::uuid[]
)
ON CONFLICT (symbol, timeframe, ts, source)
DO UPDATE SET
    open = EXCLUDED.open,
    high = EXCLUDED.high,
    low = EXCLUDED.low,
    close = EXCLUDED.close,
    volume = EXCLUDED.volume,
    vwap = COALESCE(EXCLUDED.vwap, market_candles.vwap),
    exchange = EXCLUDED.exchange,
    event_id = COALESCE(market_candles.event_id, EXCLUDED.event_id)
RETURNING symbol, ts, (xmax = 0) AS inserted;
"""

_PG_RETRY_SCHEDULE_S: tuple[float, ...] = (0.1, 0.25, 0.5, 1.0, 2.0, 5.0)


class SourceFlusher:
    """Dedicated per-source DB batch writer and Redis Stream outbox publisher."""

    def __init__(
        self,
        source: str,
        settings: IngestSettings,
        q_bars: asyncio.Queue[CanonicalBar],
        pool_live: object,
        redis: object,
        telemetry: LaneTelemetry,
        *,
        retry_schedule_s: tuple[float, ...] = _PG_RETRY_SCHEDULE_S,
    ) -> None:
        self.source = source
        self._settings = settings
        self._q_bars = q_bars
        self._pool = pool_live
        self._redis = redis
        self._telemetry = telemetry
        self._retry_schedule_s = retry_schedule_s
        self._conn_sem = asyncio.Semaphore(1)
        self._q_outbox: asyncio.Queue[CanonicalBar] = asyncio.Queue(
            maxsize=settings.outbox_queue_size
        )
        self._pub_watermark: dict[str, int] = {}

    @property
    def outbox_depth(self) -> int:
        return self._q_outbox.qsize()

    async def run(self, stop: asyncio.Event) -> None:
        """Continuously batch-persist `q_bars[source]` and dispatch inserted bars to Redis."""
        outbox_task = asyncio.create_task(
            self._drain_outbox(stop),
            name=f"outbox.{self.source}",
        )
        try:
            while not stop.is_set():
                batch = await self._collect_batch(stop)
                if not batch:
                    continue
                await self._flush_batch(batch, stop)

            # Drain any already-queued bars once stop is requested
            remaining: list[CanonicalBar] = []
            while not self._q_bars.empty() and len(remaining) < self._settings.flush_size:
                remaining.append(self._q_bars.get_nowait())
            if remaining:
                await self._flush_batch(remaining, asyncio.Event())
        finally:
            outbox_task.cancel()
            await asyncio.gather(outbox_task, return_exceptions=True)

    async def flush_once(self, *, stop: asyncio.Event | None = None) -> int:
        """Drain up to one batch from `q_bars`, persist it, and enqueue newly inserted bars."""
        effective_stop = stop or asyncio.Event()
        batch = await self._collect_batch(effective_stop)
        if not batch:
            return 0
        inserted = await self._flush_batch(batch, effective_stop)
        return len(inserted)

    async def _flush_batch(
        self,
        batch: list[CanonicalBar],
        stop: asyncio.Event,
    ) -> list[CanonicalBar]:
        batch.sort(key=lambda bar: (bar.symbol, bar.timestamp_ms))
        inserted_bars = await self._persist_with_retry(batch, stop)
        for bar in inserted_bars:
            prev_wm = self._pub_watermark.get(
                bar.symbol,
                self._telemetry.publish_watermark_ts_ms,
            )
            if bar.timestamp_ms > prev_wm:
                await self._enqueue_outbox(bar)
        return inserted_bars

    async def _collect_batch(self, stop: asyncio.Event) -> list[CanonicalBar]:
        timeout_s = self._settings.flush_ms / 1000.0
        try:
            first = await asyncio.wait_for(self._q_bars.get(), timeout=timeout_s)
        except TimeoutError:
            return []

        batch = [first]
        deadline = time.monotonic() + timeout_s
        while len(batch) < self._settings.flush_size and not stop.is_set():
            if time.monotonic() >= deadline:
                break
            try:
                batch.append(self._q_bars.get_nowait())
            except asyncio.QueueEmpty:
                break
        return batch

    async def _persist_with_retry(
        self,
        batch: list[CanonicalBar],
        stop: asyncio.Event,
    ) -> list[CanonicalBar]:
        """Retry transient Postgres / Supavisor pooler failures without dropping bars."""
        # Deduplicate intra-batch PK collisions so ON CONFLICT DO UPDATE never affects a row twice
        dedup_map: dict[tuple[str, str, int, str], CanonicalBar] = {}
        for bar in batch:
            dedup_map[(bar.symbol, bar.timeframe, bar.timestamp_ms, bar.source_wire)] = bar
        deduped = list(dedup_map.values())

        attempt = 0
        while not stop.is_set():
            try:
                newly_inserted: list[CanonicalBar] = []
                async with (
                    self._conn_sem,
                    self._pool.acquire() as conn,  # type: ignore[attr-defined]
                    conn.transaction(),
                ):
                    if len(deduped) > 1 and hasattr(conn, "fetch"):
                        rows = await conn.fetch(
                            UPSERT_BARS_BATCH_SQL,
                            [datetime.fromtimestamp(b.timestamp_ms / 1000.0, tz=UTC) for b in deduped],
                            [b.symbol for b in deduped],
                            [b.timeframe for b in deduped],
                            [b.open for b in deduped],
                            [b.high for b in deduped],
                            [b.low for b in deduped],
                            [b.close for b in deduped],
                            [b.volume for b in deduped],
                            [b.vwap for b in deduped],
                            [b.exchange for b in deduped],
                            [b.source_wire for b in deduped],
                            [b.event_id for b in deduped],
                        )
                        inserted_keys: set[tuple[str, int]] = set()
                        for r in rows:
                            if r["inserted"]:
                                r_ts: datetime = r["ts"]
                                if r_ts.tzinfo is None:
                                    r_ts = r_ts.replace(tzinfo=UTC)
                                inserted_keys.add((str(r["symbol"]), int(r_ts.timestamp() * 1000)))
                        for bar in deduped:
                            self._telemetry.persist_watermark_ts_ms = max(
                                self._telemetry.persist_watermark_ts_ms,
                                bar.timestamp_ms,
                            )
                            self._telemetry.last_bar_ts_ms = max(
                                self._telemetry.last_bar_ts_ms,
                                bar.timestamp_ms,
                            )
                            if (bar.symbol, bar.timestamp_ms) in inserted_keys:
                                newly_inserted.append(bar)
                    else:
                        for bar in deduped:
                            ts_dt = datetime.fromtimestamp(
                                bar.timestamp_ms / 1000.0,
                                tz=UTC,
                            )
                            row = await conn.fetchrow(
                                UPSERT_BAR_SQL,
                                ts_dt,
                                bar.symbol,
                                bar.timeframe,
                                bar.open,
                                bar.high,
                                bar.low,
                                bar.close,
                                bar.volume,
                                bar.vwap,
                                bar.exchange,
                                bar.source_wire,
                                bar.event_id,
                            )
                            self._telemetry.persist_watermark_ts_ms = max(
                                self._telemetry.persist_watermark_ts_ms,
                                bar.timestamp_ms,
                            )
                            self._telemetry.last_bar_ts_ms = max(
                                self._telemetry.last_bar_ts_ms,
                                bar.timestamp_ms,
                            )
                            if row and row["inserted"]:
                                newly_inserted.append(bar)
                return newly_inserted
            except asyncio.CancelledError:
                raise
            except (
                asyncpg.PostgresError,
                asyncpg.InterfaceError,
                ConnectionError,
                OSError,
                TimeoutError,
                RuntimeError,
            ) as exc:
                base_delay = self._retry_schedule_s[
                    min(attempt, len(self._retry_schedule_s) - 1)
                ]
                delay = base_delay * random.uniform(0.85, 1.15)
                attempt += 1
                self._telemetry.persist_retries += 1
                self._telemetry.last_error = str(exc)
                logger.warning(
                    "pg_batch_upsert_retry",
                    source=self.source,
                    attempt=attempt,
                    batch_size=len(batch),
                    retry_in_s=round(delay, 3),
                    error=str(exc),
                )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    pass
        return []

    async def _enqueue_outbox(self, bar: CanonicalBar) -> None:
        try:
            self._q_outbox.put_nowait(bar)
            return
        except asyncio.QueueFull:
            pass

        try:
            await asyncio.wait_for(
                self._q_outbox.put(bar),
                timeout=self._settings.outbox_pause_budget_s,
            )
            return
        except TimeoutError:
            dropped = self._q_outbox.get_nowait()
            self._q_outbox.put_nowait(bar)
            self._telemetry.outbox_dropped += 1
            logger.error(
                "outbox_full_dropped_oldest",
                source=self.source,
                dropped_ts_ms=dropped.timestamp_ms,
                dropped_symbol=dropped.symbol,
            )

    async def publish_bar(self, bar: CanonicalBar) -> str:
        """Publish a single persisted bar onto `market.bars` via `common.bus.publish_envelope`."""
        entry_id = await publish_envelope(
            self._redis,  # type: ignore[arg-type]
            "market.bars",
            bar.to_contract(),
            event_id=bar.event_id,
            maxlen=self._settings.stream_maxlen,
        )
        self._pub_watermark[bar.symbol] = max(
            self._pub_watermark.get(bar.symbol, -1),
            bar.timestamp_ms,
        )
        self._telemetry.publish_watermark_ts_ms = max(
            self._telemetry.publish_watermark_ts_ms,
            bar.timestamp_ms,
        )
        return entry_id

    async def _drain_outbox(self, stop: asyncio.Event) -> None:
        while not stop.is_set() or not self._q_outbox.empty():
            if stop.is_set() and self._q_outbox.empty():
                return
            try:
                bar = await asyncio.wait_for(self._q_outbox.get(), timeout=0.5)
            except TimeoutError:
                continue

            attempt = 0
            while not stop.is_set():
                try:
                    await self.publish_bar(bar)
                    break
                except asyncio.CancelledError:
                    raise
                except (RedisError, ConnectionError, OSError, TimeoutError, RuntimeError) as exc:
                    delay = min(5.0, 0.1 * (2 ** min(attempt, 6)))
                    attempt += 1
                    logger.warning(
                        "redis_xadd_retry",
                        source=self.source,
                        event_id=bar.event_id,
                        attempt=attempt,
                        retry_in_s=round(delay, 3),
                        error=str(exc),
                    )
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=delay)
                    except TimeoutError:
                        pass
