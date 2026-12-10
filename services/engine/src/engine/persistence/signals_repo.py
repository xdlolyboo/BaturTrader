"""PostgreSQL persistence repository for `strategy_signals`."""

from __future__ import annotations

from datetime import UTC, datetime

import asyncpg
import orjson

from engine.bus.ids import client_order_id
from engine.domain.signal import SignalEvent


class SignalRepository:
    """Persists strategy signals with required `venue` and `bar_event_id` columns."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def insert(self, sig: SignalEvent) -> None:
        oid = client_order_id(
            venue=sig.venue,
            symbol=sig.symbol,
            bar_ts=sig.bar_timestamp,
            direction=sig.direction.value,
            strategy_name=sig.strategy_name,
        )
        meta_json = orjson.dumps(
            {
                **sig.metadata,
                "venue": sig.venue,
                "source": sig.source,
                "client_order_id": oid,
            }
        ).decode()
        bar_ts_dt = datetime.fromtimestamp(sig.bar_timestamp / 1000.0, tz=UTC)

        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO strategy_signals (
                    signal_id,
                    strategy_name,
                    venue,
                    symbol,
                    direction,
                    confidence,
                    bar_event_id,
                    metadata,
                    ts,
                    created_at
                )
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7::uuid, $8::jsonb, $9, $10)
                ON CONFLICT (signal_id) DO NOTHING
                """,
                sig.signal_id,
                sig.strategy_name,
                sig.venue,
                sig.symbol,
                sig.direction.value,
                sig.confidence,
                sig.bar_event_id,
                meta_json,
                bar_ts_dt,
                sig.created_at,
            )
