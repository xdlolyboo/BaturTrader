"""Sync local Compose Postgres public showcase tables to Supabase over HTTPS.

Strictly syncs ONLY the 5 public RLS showcase tables (`showcase_heartbeats`,
`portfolio_snapshots`, `market_candles`, `orders`, `executions`). Never reads
or mirrors `strategy_signals` or `sentiment_scores` (Open-Core IP lock).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from datetime import datetime
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import structlog
from dotenv import load_dotenv

logger = structlog.get_logger(__name__)

SYNC_INTERVAL_S = float(os.environ.get("SHOWCASE_SYNC_INTERVAL_S", "5.0"))


def _serialize_value(val: Any) -> Any:
    if isinstance(val, Decimal):
        return format(val, "f")
    if isinstance(val, datetime):
        return val.isoformat()
    if val is None or isinstance(val, (str, int, float, bool)):
        return val
    return str(val)


def _rows_to_dicts(rows: list[asyncpg.Record]) -> list[dict[str, Any]]:
    return [{k: _serialize_value(v) for k, v in dict(r).items()} for r in rows]


async def _upsert_table(
    client: httpx.AsyncClient,
    table: str,
    on_conflict: str,
    rows: list[dict[str, Any]],
) -> int:
    if not rows:
        return 0
    chunk_size = 200
    total = 0
    for idx in range(0, len(rows), chunk_size):
        chunk = rows[idx : idx + chunk_size]
        resp = await client.post(
            f"/rest/v1/{table}",
            params={"on_conflict": on_conflict},
            headers={
                "Prefer": "resolution=merge-duplicates,return=minimal",
                "Content-Type": "application/json",
            },
            content=json.dumps(chunk),
        )
        if resp.status_code >= 400:
            logger.warning(
                "supabase_sync_upsert_failed",
                table=table,
                status=resp.status_code,
                body=resp.text[:300],
            )
            return total
        total += len(chunk)
    return total


async def sync_once(pool: asyncpg.Pool, client: httpx.AsyncClient) -> dict[str, int]:
    """Copy latest public showcase rows from local Postgres to Supabase."""
    counts: dict[str, int] = {}
    async with pool.acquire() as conn:
        heartbeats = await conn.fetch(
            """
            SELECT service_name, venue, status, ws_connected, last_bar_age_ms, updated_at
            FROM showcase_heartbeats
            """
        )
        snapshots = await conn.fetch(
            """
            SELECT ts, venue, source, equity, cash, buying_power, unrealized_pnl
            FROM portfolio_snapshots
            WHERE ts >= now() - INTERVAL '24 hours'
            ORDER BY ts DESC
            LIMIT 1000
            """
        )
        candles = await conn.fetch(
            """
            SELECT candle_id, ts, symbol, timeframe, open, high, low, close, volume,
                   vwap, exchange, source, event_id, ingested_at
            FROM market_candles
            WHERE ts >= now() - INTERVAL '6 hours'
            ORDER BY ts DESC
            LIMIT 1500
            """
        )
        orders = await conn.fetch(
            """
            SELECT order_id, client_order_id, broker_order_id, signal_id, venue, symbol,
                   side, order_type, qty, notional, price, time_in_force, status,
                   reject_reason, created_at, updated_at
            FROM orders
            ORDER BY created_at DESC
            LIMIT 250
            """
        )
        executions = await conn.fetch(
            """
            SELECT exec_id, order_id, venue, broker_exec_id, price, qty, fee, ts, created_at
            FROM executions
            ORDER BY ts DESC
            LIMIT 250
            """
        )

    counts["showcase_heartbeats"] = await _upsert_table(
        client, "showcase_heartbeats", "service_name", _rows_to_dicts(heartbeats)
    )
    counts["portfolio_snapshots"] = await _upsert_table(
        client, "portfolio_snapshots", "ts,venue", _rows_to_dicts(snapshots)
    )
    counts["market_candles"] = await _upsert_table(
        client, "market_candles", "symbol,timeframe,ts,source", _rows_to_dicts(candles)
    )
    counts["orders"] = await _upsert_table(
        client, "orders", "order_id", _rows_to_dicts(orders)
    )
    counts["executions"] = await _upsert_table(
        client, "executions", "exec_id", _rows_to_dicts(executions)
    )
    return counts


async def run_loop(*, once: bool = False) -> None:
    load_dotenv(override=False)
    db_url = os.environ.get("DATABASE_URL", "").strip()
    supabase_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    supabase_secret = os.environ.get("SUPABASE_SECRET_KEY", "").strip()

    if not db_url or not supabase_url or not supabase_secret:
        logger.warning("supabase_sync_disabled_missing_env")
        return
    if "supabase.co" in db_url or "supabase.com" in db_url:
        logger.info("supabase_sync_skipped_native_supabase_db")
        return

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    pool = await asyncpg.create_pool(dsn=db_url, min_size=1, max_size=2, statement_cache_size=0)
    headers = {
        "apikey": supabase_secret,
        "Authorization": f"Bearer {supabase_secret}",
    }
    try:
        async with httpx.AsyncClient(base_url=supabase_url, headers=headers, timeout=15.0) as client:
            while not stop_event.is_set():
                try:
                    counts = await sync_once(pool, client)
                    logger.info("supabase_showcase_synced", **counts)
                except (asyncpg.PostgresError, httpx.HTTPError, OSError, TimeoutError) as exc:
                    logger.warning("supabase_sync_cycle_error", error=str(exc))
                if once:
                    return
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=SYNC_INTERVAL_S)
                except TimeoutError:
                    pass
    finally:
        await pool.close()


def main() -> int:
    once = "--once" in sys.argv
    asyncio.run(run_loop(once=once))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
