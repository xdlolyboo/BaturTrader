"""OKX Demo Business WS (`candle1m`) + Public WS (`trades`) listeners."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import structlog

from common.paper_gate import guarded_ws_connect
from ingest.config import IngestSettings
from ingest.okx.decode import (
    decode_confirmed_candles,
    decode_trades,
    decode_unconfirmed_candles,
)
from ingest.okx.rest import fetch_gap_bars
from ingest.supervisor import LaneTelemetry, VenueBarSink, supervise
from ingest.symbols import to_vendor

logger = structlog.get_logger(__name__)

IDLE_TIMEOUT_S = 25.0
PING_INTERVAL_S = 20.0


async def _okx_ping_loop(ws: Any, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=PING_INTERVAL_S)
            return
        except TimeoutError:
            await ws.send("ping")


class OKXDemoBusinessCandleWS:
    """Hot-path `candle1m` listener on `OKX_WS_BUSINESS_URL` (`wspap.okx.com/ws/v5/business`)."""

    def __init__(
        self,
        settings: IngestSettings,
        sink: VenueBarSink,
        telemetry: LaneTelemetry,
    ) -> None:
        self._settings = settings
        self._sink = sink
        self._telemetry = telemetry
        self._symbols = list(settings.symbols_okx_demo)
        self._allowed = set(self._symbols)
        self._inst_ids = [to_vendor("OKX", sym) for sym in self._symbols]

    async def backfill_range(self, symbols: list[str], start_ms: int, end_ms: int) -> int:
        bars = await fetch_gap_bars(
            self._settings.okx_rest_url,
            symbols,
            start_ms,
            end_ms,
        )
        for bar in bars:
            await self._sink.push_bar(bar, check_gap=False)
        return len(bars)

    async def run(self, stop: asyncio.Event) -> None:
        if not self._inst_ids:
            return

        async with guarded_ws_connect(
            self._settings.okx_ws_business_url,
            "OKX",
            close_timeout=2.0,
            max_queue=None,
        ) as ws:
            sub_msg = {
                "id": "ingestokxcandles",
                "op": "subscribe",
                "args": [{"channel": "candle1m", "instId": inst} for inst in self._inst_ids],
            }
            await ws.send(json.dumps(sub_msg))
            self._telemetry.connected = True
            self._telemetry.reconnect_count += 1

            now_ms = int(time.time() * 1000)
            wm = self._telemetry.persist_watermark_ts_ms
            lookback_floor = now_ms - 5_400_000
            start_ms = max(wm, lookback_floor) if wm > 0 else now_ms - 3_600_000
            try:
                await self.backfill_range(self._symbols, start_ms, now_ms)
            except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.warning("okx_initial_backfill_failed", error=str(exc))

            ping_task = asyncio.create_task(_okx_ping_loop(ws, stop), name="okx.business.ping")
            try:
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=IDLE_TIMEOUT_S)
                    if raw == "pong":
                        continue
                    payload = json.loads(raw)
                    if isinstance(payload, dict) and payload.get("event") == "error":
                        raise RuntimeError(f"okx business ws error: {payload!r}")
                    for bar in decode_confirmed_candles(payload, allowed_symbols=self._allowed):
                        await self._sink.push_bar(bar)
                    for unclosed in decode_unconfirmed_candles(
                        payload,
                        allowed_symbols=self._allowed,
                    ):
                        self._sink.update_unclosed(unclosed.symbol, unclosed)
            finally:
                self._telemetry.connected = False
                ping_task.cancel()
                await asyncio.gather(ping_task, return_exceptions=True)


class OKXDemoPublicTradeWS:
    """Warm-path `trades` listener on `OKX_WS_PUBLIC_URL` (`wspap.okx.com/ws/v5/public`)."""

    def __init__(
        self,
        settings: IngestSettings,
        sink: VenueBarSink,
    ) -> None:
        self._settings = settings
        self._sink = sink
        self._symbols = list(settings.symbols_okx_demo)
        self._allowed = set(self._symbols)
        self._inst_ids = [to_vendor("OKX", sym) for sym in self._symbols]

    async def run(self, stop: asyncio.Event) -> None:
        if not self._inst_ids:
            return

        async with guarded_ws_connect(
            self._settings.okx_ws_public_url,
            "OKX",
            close_timeout=2.0,
            max_queue=None,
        ) as ws:
            sub_msg = {
                "id": "ingestokxtrades",
                "op": "subscribe",
                "args": [{"channel": "trades", "instId": inst} for inst in self._inst_ids],
            }
            await ws.send(json.dumps(sub_msg))
            ping_task = asyncio.create_task(_okx_ping_loop(ws, stop), name="okx.public.ping")
            try:
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=IDLE_TIMEOUT_S)
                    if raw == "pong":
                        continue
                    payload = json.loads(raw)
                    if isinstance(payload, dict) and payload.get("event") == "error":
                        raise RuntimeError(f"okx public ws error: {payload!r}")
                    for tick in decode_trades(payload, allowed_symbols=self._allowed):
                        self._sink.push_tick(tick)
            finally:
                ping_task.cancel()
                await asyncio.gather(ping_task, return_exceptions=True)


class OKXDemoWS:
    """Runs OKX Business WS (`candle1m`) and Public WS (`trades`) independently."""

    def __init__(
        self,
        settings: IngestSettings,
        sink: VenueBarSink,
        telemetry: LaneTelemetry,
    ) -> None:
        self.business = OKXDemoBusinessCandleWS(settings, sink, telemetry)
        self.public = OKXDemoPublicTradeWS(settings, sink)

    async def backfill_range(self, symbols: list[str], start_ms: int, end_ms: int) -> int:
        return await self.business.backfill_range(symbols, start_ms, end_ms)

    async def run(self, stop: asyncio.Event) -> None:
        public_task = asyncio.create_task(
            supervise("listener.OKX.public", lambda: self.public.run(stop), stop),
            name="listener.OKX.public",
        )
        try:
            await self.business.run(stop)
        finally:
            public_task.cancel()
            await asyncio.gather(public_task, return_exceptions=True)
