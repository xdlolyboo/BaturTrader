"""Binance Spot Testnet WebSocket listener (no production failover)."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import structlog

from common.paper_gate import guarded_ws_connect
from ingest.binance.decode import decode_closed_kline, decode_trade, decode_unclosed_kline
from ingest.binance.rest import GeoBlockError, fetch_gap_bars
from ingest.config import IngestSettings
from ingest.supervisor import LaneTelemetry, VenueBarSink
from ingest.symbols import to_vendor

logger = structlog.get_logger(__name__)

IDLE_TIMEOUT_S = 20.0


class BinanceTestnetWS:
    """Manages one Binance Spot Testnet WebSocket session and REST backfill."""

    def __init__(
        self,
        settings: IngestSettings,
        sink: VenueBarSink,
        telemetry: LaneTelemetry,
    ) -> None:
        self._settings = settings
        self._sink = sink
        self._telemetry = telemetry
        self._symbols = list(settings.symbols_binance_testnet)
        self._allowed = set(self._symbols)

    async def backfill_range(self, symbols: list[str], start_ms: int, end_ms: int) -> int:
        try:
            bars = await fetch_gap_bars(
                self._settings.binance_rest_url,
                symbols,
                start_ms,
                end_ms,
            )
        except GeoBlockError:
            self._telemetry.geo_blocks += 1
            raise
        for bar in bars:
            await self._sink.push_bar(bar, check_gap=False)
        return len(bars)

    async def run(self, stop: asyncio.Event) -> None:
        """Run one Binance Spot Testnet WS session until disconnect or stop."""
        if not self._symbols:
            return

        params: list[str] = []
        for sym in self._symbols:
            vendor_lower = to_vendor("BINANCE", sym).lower()
            params.append(f"{vendor_lower}@kline_1m")
            params.append(f"{vendor_lower}@trade")

        async with guarded_ws_connect(
            self._settings.binance_ws_url,
            "BINANCE",
            close_timeout=2.0,
            max_queue=None,
        ) as ws:
            await ws.send(json.dumps({"method": "SUBSCRIBE", "params": params, "id": 1}))
            self._telemetry.connected = True
            self._telemetry.reconnect_count += 1

            now_ms = int(time.time() * 1000)
            wm = self._telemetry.persist_watermark_ts_ms
            lookback_floor = now_ms - 5_400_000
            start_ms = max(wm, lookback_floor) if wm > 0 else now_ms - 3_600_000
            try:
                await self.backfill_range(self._symbols, start_ms, now_ms)
            except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.warning("binance_initial_backfill_failed", error=str(exc))

            try:
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=IDLE_TIMEOUT_S)
                    msg = json.loads(raw)
                    if isinstance(msg, dict) and msg.get("error") is not None:
                        raise RuntimeError(f"binance ws error: {msg!r}")

                    bar = decode_closed_kline(msg, allowed_symbols=self._allowed)
                    if bar is not None:
                        await self._sink.push_bar(bar)
                        continue

                    unclosed = decode_unclosed_kline(msg, allowed_symbols=self._allowed)
                    if unclosed is not None:
                        self._sink.update_unclosed(unclosed.symbol, unclosed)
                        continue

                    tick = decode_trade(msg, allowed_symbols=self._allowed)
                    if tick is not None:
                        self._sink.push_tick(tick)
            finally:
                self._telemetry.connected = False
