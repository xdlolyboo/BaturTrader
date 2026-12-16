"""Bybit V5 Testnet Spot WebSocket listener with ping/pong heartbeat."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import structlog

from common.paper_gate import guarded_ws_connect
from ingest.bybit.decode import (
    decode_confirmed_klines,
    decode_trades,
    decode_unconfirmed_klines,
)
from ingest.bybit.rest import fetch_gap_bars
from ingest.config import IngestSettings
from ingest.supervisor import LaneTelemetry, VenueBarSink
from ingest.symbols import to_vendor

logger = structlog.get_logger(__name__)

IDLE_TIMEOUT_S = 25.0
PING_INTERVAL_S = 20.0


class BybitTestnetSpotWS:
    """Manages one Bybit V5 Testnet Spot WS session with application ping/pong."""

    def __init__(
        self,
        settings: IngestSettings,
        sink: VenueBarSink,
        telemetry: LaneTelemetry,
    ) -> None:
        self._settings = settings
        self._sink = sink
        self._telemetry = telemetry
        self._symbols = list(settings.symbols_bybit_testnet)
        self._allowed = set(self._symbols)

    async def backfill_range(self, symbols: list[str], start_ms: int, end_ms: int) -> int:
        bars = await fetch_gap_bars(
            self._settings.bybit_rest_url,
            symbols,
            start_ms,
            end_ms,
        )
        for bar in bars:
            await self._sink.push_bar(bar, check_gap=False)
        return len(bars)

    async def run(self, stop: asyncio.Event) -> None:
        """Run one Bybit V5 Spot Testnet WS session until disconnect or stop."""
        if not self._symbols:
            return

        args: list[str] = []
        for sym in self._symbols:
            vendor = to_vendor("BYBIT", sym)
            args.append(f"kline.1.{vendor}")
            args.append(f"publicTrade.{vendor}")

        async with guarded_ws_connect(
            self._settings.bybit_ws_public_url,
            "BYBIT",
            close_timeout=2.0,
            max_queue=None,
        ) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))
            self._telemetry.connected = True
            self._telemetry.reconnect_count += 1

            now_ms = int(time.time() * 1000)
            wm = self._telemetry.persist_watermark_ts_ms
            lookback_floor = now_ms - 5_400_000
            start_ms = max(wm, lookback_floor) if wm > 0 else now_ms - 3_600_000
            try:
                await self.backfill_range(self._symbols, start_ms, now_ms)
            except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.warning("bybit_initial_backfill_failed", error=str(exc))

            ping_task = asyncio.create_task(self._ping_loop(ws, stop), name="bybit.ping")
            try:
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=IDLE_TIMEOUT_S)
                    msg = json.loads(raw)
                    if not isinstance(msg, dict):
                        continue
                    op = msg.get("op")
                    if op == "pong" or msg.get("ret_msg") == "pong":
                        continue
                    if op == "subscribe":
                        if msg.get("success") is False:
                            raise RuntimeError(f"bybit subscribe failed: {msg!r}")
                        continue

                    bars = decode_confirmed_klines(msg, allowed_symbols=self._allowed)
                    for bar in bars:
                        await self._sink.push_bar(bar)

                    for unclosed in decode_unconfirmed_klines(msg, allowed_symbols=self._allowed):
                        self._sink.update_unclosed(unclosed.symbol, unclosed)

                    for tick in decode_trades(msg, allowed_symbols=self._allowed):
                        self._sink.push_tick(tick)
            finally:
                self._telemetry.connected = False
                ping_task.cancel()
                await asyncio.gather(ping_task, return_exceptions=True)

    async def _ping_loop(self, ws: Any, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=PING_INTERVAL_S)
                return
            except TimeoutError:
                await ws.send(json.dumps({"op": "ping"}))
