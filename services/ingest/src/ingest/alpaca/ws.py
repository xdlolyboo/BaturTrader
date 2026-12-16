"""Alpaca crypto WebSocket listener with auth, gap recovery, and backpressure."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import structlog

from common.paper_gate import guarded_ws_connect
from ingest.alpaca.decode import decode_bar, decode_quote, decode_trade, decode_unclosed_bar
from ingest.alpaca.rest import fetch_gap_bars
from ingest.config import IngestSettings
from ingest.supervisor import LaneTelemetry, VenueBarSink

logger = structlog.get_logger(__name__)

IDLE_TIMEOUT_S = 15.0
PING_INTERVAL_S = 10.0


class AlpacaCryptoWS:
    """Manages one Alpaca crypto data WebSocket session and REST backfill."""

    def __init__(
        self,
        settings: IngestSettings,
        sink: VenueBarSink,
        telemetry: LaneTelemetry,
    ) -> None:
        self._settings = settings
        self._sink = sink
        self._telemetry = telemetry
        self._symbols = list(settings.symbols_alpaca_paper)
        self._allowed = set(self._symbols)
        self._consecutive_auth_failures = 0

    async def backfill_range(self, symbols: list[str], start_ms: int, end_ms: int) -> int:
        bars = await fetch_gap_bars(
            self._settings.alpaca_data_rest_url,
            self._settings.alpaca_api_key,
            self._settings.alpaca_api_secret,
            symbols,
            start_ms,
            end_ms,
        )
        for bar in bars:
            await self._sink.push_bar(bar, check_gap=False)
        return len(bars)

    async def run(self, stop: asyncio.Event) -> None:
        """Run a single Alpaca WS connection lifecycle until disconnect or stop."""
        if not self._symbols:
            return
        if not self._settings.alpaca_api_key or not self._settings.alpaca_api_secret:
            logger.warning("alpaca_keys_missing_listener_idle")
            await stop.wait()
            return

        if self._consecutive_auth_failures >= 5:
            logger.error("alpaca_auth_halted_5m")
            try:
                await asyncio.wait_for(stop.wait(), timeout=300.0)
            except TimeoutError:
                self._consecutive_auth_failures = 0
            return

        async with guarded_ws_connect(
            self._settings.alpaca_data_wss_url,
            "ALPACA",
            ping_interval=PING_INTERVAL_S,
            close_timeout=2.0,
            max_queue=None,
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "action": "auth",
                        "key": self._settings.alpaca_api_key,
                        "secret": self._settings.alpaca_api_secret,
                    }
                )
            )
            await self._wait_for_auth(ws)
            self._consecutive_auth_failures = 0

            sub_payload: dict[str, Any] = {"action": "subscribe"}
            for channel in self._settings.channels_alpaca:
                if channel in {"trades", "quotes", "bars"}:
                    sub_payload[channel] = self._symbols
            await ws.send(json.dumps(sub_payload))

            self._telemetry.connected = True
            self._telemetry.reconnect_count += 1

            now_ms = int(time.time() * 1000)
            wm = self._telemetry.persist_watermark_ts_ms
            lookback_floor = now_ms - 5_400_000
            start_ms = max(wm, lookback_floor) if wm > 0 else now_ms - 3_600_000
            try:
                await self.backfill_range(self._symbols, start_ms, now_ms)
            except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.warning("alpaca_initial_backfill_failed", error=str(exc))

            try:
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=IDLE_TIMEOUT_S)
                    frames = json.loads(raw)
                    frame_list = frames if isinstance(frames, list) else [frames]
                    for frame in frame_list:
                        await self._handle_frame(frame)
            finally:
                self._telemetry.connected = False

    async def _wait_for_auth(self, ws: Any) -> None:
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=IDLE_TIMEOUT_S)
            frames = json.loads(raw)
            frame_list = frames if isinstance(frames, list) else [frames]
            for frame in frame_list:
                t = frame.get("T")
                if t == "error":
                    self._consecutive_auth_failures += 1
                    raise PermissionError(f"alpaca ws auth failed: {frame!r}")
                if t == "success" and frame.get("msg") == "authenticated":
                    return

    async def _handle_frame(self, frame: dict[str, Any]) -> None:
        msg_type = frame.get("T")
        if msg_type == "error":
            raise RuntimeError(f"alpaca ws error frame: {frame!r}")
        if msg_type in {"success", "subscription", "d", "o"}:
            return
        if msg_type == "b":
            bar = decode_bar(frame, allowed_symbols=self._allowed)
            if bar is not None:
                await self._sink.push_bar(bar)
            return
        if msg_type == "u":
            bar = decode_unclosed_bar(frame, allowed_symbols=self._allowed)
            if bar is not None:
                self._sink.update_unclosed(bar.symbol, bar)
            return
        if msg_type == "t":
            tick = decode_trade(frame, allowed_symbols=self._allowed)
            if tick is not None:
                self._sink.push_tick(tick)
            return
        if msg_type == "q":
            tick = decode_quote(frame, allowed_symbols=self._allowed)
            if tick is not None:
                self._sink.push_tick(tick)
