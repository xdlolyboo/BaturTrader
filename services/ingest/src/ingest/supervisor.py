"""Independent per-lane task supervision, lane telemetry, and isolated bar sink."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx
import structlog

from ingest.models import CanonicalBar, CanonicalTick

logger = structlog.get_logger(__name__)

GapCallback = Callable[[str, int, int], Awaitable[None]]


@dataclass(slots=True)
class LaneTelemetry:
    """Per-source operational telemetry surfaced via `/admin/lanes` and heartbeats."""

    source: str
    enabled: bool = True
    connected: bool = False
    paused: bool = False
    last_bar_ts_ms: int = -1
    reconnect_count: int = 0
    listener_restarts: int = 0
    persist_watermark_ts_ms: int = -1
    publish_watermark_ts_ms: int = -1
    geo_blocks: int = 0
    persist_retries: int = 0
    outbox_dropped: int = 0
    last_error: str = ""
    symbol_watermarks: dict[str, int] = field(default_factory=dict)

    def last_bar_age_ms(self, now_ms: int | None = None) -> int:
        if self.last_bar_ts_ms <= 0:
            return -1
        current = now_ms if now_ms is not None else int(time.time() * 1000)
        return max(0, current - self.last_bar_ts_ms)


class VenueBarSink:
    """Routes closed bars, unclosed bars, and ticks for a single venue with gap checks."""

    def __init__(
        self,
        source: str,
        q_bars: asyncio.Queue[CanonicalBar],
        telemetry: LaneTelemetry,
        *,
        q_ticks: asyncio.Queue[CanonicalTick] | None = None,
        ws_pause_budget_s: float = 30.0,
        gap_callback: GapCallback | None = None,
    ) -> None:
        self.source = source
        self.q_bars = q_bars
        self.q_ticks = q_ticks
        self.telemetry = telemetry
        self.ws_pause_budget_s = ws_pause_budget_s
        self._gap_callback = gap_callback
        self.latest_unclosed: dict[str, CanonicalBar] = {}
        self.latest_ticks: dict[str, CanonicalTick] = {}
        self._gap_tasks: set[asyncio.Task[None]] = set()

    async def push_bar(self, bar: CanonicalBar, *, check_gap: bool = True) -> None:
        """Enqueue a closed 1Min bar into `q_bars[source]` with per-source backpressure."""
        prev_wm = self.telemetry.symbol_watermarks.get(
            bar.symbol,
            self.telemetry.persist_watermark_ts_ms,
        )
        if check_gap and prev_wm > 0:
            expected_next = prev_wm + 60_000
            if bar.timestamp_ms > expected_next and self._gap_callback is not None:
                self._spawn_gap_fill(bar.symbol, prev_wm, bar.timestamp_ms)

        if bar.timestamp_ms > prev_wm:
            self.telemetry.symbol_watermarks[bar.symbol] = bar.timestamp_ms
        self.telemetry.last_bar_ts_ms = max(self.telemetry.last_bar_ts_ms, bar.timestamp_ms)

        try:
            self.q_bars.put_nowait(bar)
            return
        except asyncio.QueueFull:
            pass

        try:
            await asyncio.wait_for(self.q_bars.put(bar), timeout=1.0)
            return
        except TimeoutError:
            pass

        self.telemetry.paused = True
        logger.warning(
            "ws_reader_paused_backpressure",
            source=self.source,
            symbol=bar.symbol,
            q_bars_depth=self.q_bars.qsize(),
        )
        try:
            await asyncio.wait_for(self.q_bars.put(bar), timeout=self.ws_pause_budget_s)
        finally:
            self.telemetry.paused = False

    def _spawn_gap_fill(self, symbol: str, from_ms: int, to_ms: int) -> None:
        assert self._gap_callback is not None
        cb = self._gap_callback

        async def _run() -> None:
            try:
                await cb(symbol, from_ms, to_ms)
            except asyncio.CancelledError:
                raise
            except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.warning(
                    "gap_fill_failed",
                    source=self.source,
                    symbol=symbol,
                    from_ms=from_ms,
                    to_ms=to_ms,
                    error=str(exc),
                )

        task = asyncio.create_task(_run(), name=f"gap.{self.source}.{symbol}")
        self._gap_tasks.add(task)
        task.add_done_callback(self._gap_tasks.discard)

    def push_tick(self, tick: CanonicalTick) -> None:
        """Record latest warm-path tick without ever blocking the WS reader."""
        self.latest_ticks[tick.symbol] = tick
        if self.q_ticks is None:
            return
        try:
            self.q_ticks.put_nowait(tick)
        except asyncio.QueueFull:
            try:
                self.q_ticks.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                self.q_ticks.put_nowait(tick)
            except asyncio.QueueFull:
                pass

    def update_unclosed(self, symbol: str, bar: CanonicalBar) -> None:
        self.latest_unclosed[symbol] = bar


async def supervise(
    name: str,
    factory: Callable[[], Awaitable[None]],
    stop: asyncio.Event,
    telemetry: LaneTelemetry | None = None,
    *,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    reset_after_s: float = 30.0,
) -> None:
    """Supervise a single background task with exponential backoff and sibling isolation.

    Never wraps multiple lanes in an `asyncio.TaskGroup`, so a crash in one lane
    only restarts that lane and leaves all sibling lanes running.
    """
    attempt = 0
    while not stop.is_set():
        started = time.monotonic()
        try:
            await factory()
            if stop.is_set():
                return
            if time.monotonic() - started >= reset_after_s:
                attempt = 0
                delay = base_delay
            else:
                delay = min(max_delay, base_delay * (2 ** min(attempt, 6)))
                attempt += 1
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if telemetry is not None:
                telemetry.connected = False
                telemetry.listener_restarts += 1
                telemetry.last_error = str(exc)
            logger.exception("supervised_task_crashed", task=name, attempt=attempt + 1)
            if time.monotonic() - started >= reset_after_s:
                attempt = 0
            delay = min(max_delay, base_delay * (2 ** min(attempt, 6))) * random.uniform(0.8, 1.2)
            attempt += 1
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
