"""Background task supervisor with exponential backoff and fail-closed circuit breaker."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

import structlog

from executor.adapters.base import ExtendedBrokerAdapter
from executor.domain import Venue
from executor.risk import KillSwitchManager

log = structlog.get_logger(__name__)

MAX_CONSECUTIVE_FAILURES = 5
FAILURE_WINDOW_SEC = 60.0


async def supervise_task(
    name: str,
    coro_factory: Callable[[], Awaitable[None]],
    *,
    venue: Venue,
    kill_switch: KillSwitchManager,
    adapter: ExtendedBrokerAdapter,
    notify_pub: Any,
    critical: bool = True,
    max_failures: int = MAX_CONSECUTIVE_FAILURES,
    window_sec: float = FAILURE_WINDOW_SEC,
    initial_backoff_s: float = 0.5,
    max_backoff_s: float = 15.0,
) -> None:
    """Run coro_factory() in a loop; fail-close this venue after >=5 failures in 60s."""
    failure_timestamps: deque[float] = deque()
    backoff = initial_backoff_s

    while True:
        try:
            await coro_factory()
            failure_timestamps.clear()
            backoff = initial_backoff_s
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            now = time.monotonic()
            failure_timestamps.append(now)
            while failure_timestamps and (now - failure_timestamps[0]) > window_sec:
                failure_timestamps.popleft()

            fail_count = len(failure_timestamps)
            log.exception(
                "supervised_task_failed",
                task=name,
                venue=venue.value,
                fail_count_window=fail_count,
                backoff_s=backoff,
                error=str(exc),
            )

            if critical and fail_count >= max_failures:
                log.critical(
                    "supervisor_fail_closing_venue",
                    task=name,
                    venue=venue.value,
                    fail_count_window=fail_count,
                )
                await kill_switch.arm_venue(reason=f"SUPERVISOR_MAX_FAILURES:{name}")
                with contextlib.suppress(Exception):
                    await adapter.cancel_all_open_orders()
                await notify_pub.publish_risk_breach(
                    venue=venue,
                    reason="SUPERVISOR_CIRCUIT_BREAKER",
                    detail=f"Task {name} failed {fail_count} times in {window_sec}s: {exc}",
                    client_order_id="",
                    symbol="",
                    critical=True,
                )
                return

            await asyncio.sleep(backoff)
            backoff = min(max_backoff_s, backoff * 2.0)
