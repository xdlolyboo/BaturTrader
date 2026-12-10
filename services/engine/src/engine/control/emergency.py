"""Emergency control, Option A kill-isolation, 1.0s MGET poller, and 5.0s fail-closed."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import redis.asyncio as redis
import structlog
from redis.exceptions import RedisError

from common.contracts import (
    EmergencyCommandEvent,
    ExecutionReportEvent,
    NotificationSeverity,
)
from engine.domain.enums import VenueId
from engine.loop.lanes import VenueLane
from engine.loop.routing import ORDERED_VENUES

log = structlog.get_logger(__name__)

GLOBAL_KILL_KEY = "risk:kill_switch"
VENUE_KILL_KEYS: dict[VenueId, str] = {
    VenueId.ALPACA_PAPER: "risk:kill_switch:alpaca_paper",
    VenueId.BINANCE_TESTNET: "risk:kill_switch:binance_testnet",
    VenueId.BYBIT_TESTNET: "risk:kill_switch:bybit_testnet",
    VenueId.OKX_DEMO: "risk:kill_switch:okx_demo",
}
MGET_KILL_KEYS: list[str] = [GLOBAL_KILL_KEY, *[VENUE_KILL_KEYS[v] for v in ORDERED_VENUES]]


def _enum_name(val: Any, prefix: str) -> str:
    raw = val.name if hasattr(val, "name") else str(val)
    return raw.strip().upper().removeprefix(prefix)


class EmergencyController:
    """Manages global pause/kill, per-venue halt isolation (Option A),
    1.0s Redis kill-key polling, and 5.0s fail-closed Redis degradation.
    """

    def __init__(
        self,
        redis_client: redis.Redis,
        lanes: dict[VenueId, VenueLane],
        ops_heartbeat: Any,
        notify_publisher: Any,
        poll_interval_sec: float = 1.0,
        fail_closed_sec: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redis = redis_client
        self._lanes = lanes
        self._ops = ops_heartbeat
        self._notify = notify_publisher
        self.poll_interval_sec = poll_interval_sec
        self.fail_closed_sec = fail_closed_sec
        self._clock = clock

        self.paused: bool = False
        self.killed: bool = False
        self.redis_degraded: bool = False
        self._last_redis_ok_mono: float = self._clock()
        self._seen_cmd_ids: OrderedDict[str, None] = OrderedDict()

    def _remember_cmd(self, event_id: str) -> None:
        self._seen_cmd_ids[event_id] = None
        self._seen_cmd_ids.move_to_end(event_id)
        if len(self._seen_cmd_ids) > 1_000:
            self._seen_cmd_ids.popitem(last=False)

    @property
    def allows_new_orders(self) -> bool:
        return not self.paused and not self.killed and not self.redis_degraded

    def allows_new_orders_for(self, venue: VenueId) -> bool:
        if not self.allows_new_orders:
            return False
        lane = self._lanes.get(venue)
        return lane is not None and not lane.halted

    async def poll_kill_keys_once(self) -> None:
        """Single MGET across global `risk:kill_switch` and all 4 `risk:kill_switch:{venue}` keys."""
        try:
            values = await self._redis.mget(MGET_KILL_KEYS)
            self._last_redis_ok_mono = self._clock()
            if self.redis_degraded:
                log.info("engine_redis_recovered_from_degraded")
                self.redis_degraded = False

            global_armed = bool(values[0])
            if global_armed:
                self.killed = True
                self.paused = True

            for idx, venue in enumerate(ORDERED_VENUES, start=1):
                venue_armed = bool(values[idx])
                if venue_armed:
                    self._lanes[venue].halted = True
                elif not self.killed:
                    self._lanes[venue].halted = False
        except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
            elapsed = self._clock() - self._last_redis_ok_mono
            log.warning("engine_kill_poll_failed", elapsed_sec=round(elapsed, 2), error=str(exc))
            if elapsed >= self.fail_closed_sec and not self.redis_degraded:
                self.redis_degraded = True
                log.error(
                    "engine_redis_fail_closed_activated",
                    elapsed_sec=round(elapsed, 2),
                    threshold_sec=self.fail_closed_sec,
                )

    async def poll_kill_keys_loop(self, stop_event: asyncio.Event) -> None:
        """Supervised background task polling all 5 kill keys every `poll_interval_sec`."""
        await self.poll_kill_keys_once()
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval_sec)
            except TimeoutError:
                await self.poll_kill_keys_once()

    async def on_execution_report(
        self,
        report: ExecutionReportEvent,
        resolved_venue: VenueId,
    ) -> None:
        """Option A Kill Isolation: never set global `killed=True` solely from reject_reason.

        Inspect Redis `risk:kill_switch` vs `risk:kill_switch:{venue}` to scope the halt.
        """
        reason = (report.reject_reason or "").strip().upper()
        if reason not in ("RISK_KILL_SWITCH", "KILL_SWITCH"):
            return

        try:
            global_val, venue_val = await self._redis.mget(
                [GLOBAL_KILL_KEY, VENUE_KILL_KEYS[resolved_venue]]
            )
            self._last_redis_ok_mono = self._clock()
        except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
            log.error(
                "engine_report_kill_scope_redis_error",
                venue=resolved_venue.value,
                error=str(exc),
            )
            self._lanes[resolved_venue].halted = True
            if (self._clock() - self._last_redis_ok_mono) >= self.fail_closed_sec:
                self.redis_degraded = True
            return

        if bool(global_val):
            self.killed = True
            self.paused = True
            log.warning("engine_global_kill_latched_from_report", event_id=report.event_id)
        else:
            self._lanes[resolved_venue].halted = True
            log.warning(
                "engine_venue_lane_halted_from_report",
                venue=resolved_venue.value,
                venue_key_armed=bool(venue_val),
                event_id=report.event_id,
            )

    async def on_command(self, cmd: EmergencyCommandEvent) -> None:
        """Process inbound EmergencyCommandEvent targeted at ENGINE or BOTH."""
        if cmd.event_id in self._seen_cmd_ids:
            return
        target = _enum_name(cmd.target, "COMMAND_TARGET_")
        if target not in ("ENGINE", "BOTH"):
            return
        self._remember_cmd(cmd.event_id)

        command = _enum_name(cmd.command, "EMERGENCY_COMMAND_")
        venue_str = (getattr(cmd, "venue", None) or "").strip()

        if venue_str in {v.value for v in VenueId} and command == "KILL":
            target_venue = VenueId(venue_str)
            self._lanes[target_venue].halted = True
            await self._notify.system(
                command="KILL_VENUE",
                emergency_event_id=cmd.event_id,
                venue=venue_str,
                severity=NotificationSeverity.NOTIFICATION_SEVERITY_CRITICAL,
                payload_json={
                    "source": "engine",
                    "command": "KILL_VENUE",
                    "venue": venue_str,
                    "event_id": cmd.event_id,
                },
            )
            return

        if command == "KILL":
            self.killed = True
            self.paused = True
        elif command == "PAUSE":
            self.paused = True
        elif command == "RESUME":
            await self.poll_kill_keys_once()
            if self.killed or self.redis_degraded:
                return
            self.paused = False

        await self._ops.set_paused(self.paused or self.killed)
        severity = (
            NotificationSeverity.NOTIFICATION_SEVERITY_CRITICAL
            if command == "KILL"
            else NotificationSeverity.NOTIFICATION_SEVERITY_WARN
            if command == "PAUSE"
            else NotificationSeverity.NOTIFICATION_SEVERITY_INFO
        )
        await self._notify.system(
            command=command,
            emergency_event_id=cmd.event_id,
            severity=severity,
            payload_json={
                "source": "engine",
                "command": command,
                "event_id": cmd.event_id,
                "paused": self.paused,
                "killed": self.killed,
                "venues": [v.value for v in ORDERED_VENUES],
            },
        )
