"""Distributed Redis leader lease with fencing tokens and graceful SIGTERM handover.

Lease keys:
  - ingest            -> lease:ingest
  - engine            -> lease:engine
  - executor-alpaca   -> lease:executor:alpaca_paper
  - executor-binance  -> lease:executor:binance_testnet
  - executor-bybit    -> lease:executor:bybit_testnet
  - executor-okx      -> lease:executor:okx_demo
  - telegram          -> lease:telegram
  - sentiment         -> lease:sentiment
"""

from __future__ import annotations

import asyncio
import inspect
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, cast

import httpx
import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = structlog.get_logger(__name__)

# Atomic Lua scripts:
# 1. Acquire lease if absent or already owned by instance_id; increment fencing token on new acquisition.
_ACQUIRE_LUA = """
local current = redis.call('GET', KEYS[1])
if not current then
    local fence = redis.call('INCR', KEYS[2])
    local val = ARGV[1] .. ':' .. tostring(fence)
    redis.call('SET', KEYS[1], val, 'PX', tonumber(ARGV[2]))
    return {1, fence}
end
local sep = string.find(current, ':')
if not sep then
    local fence = redis.call('INCR', KEYS[2])
    local val = ARGV[1] .. ':' .. tostring(fence)
    redis.call('SET', KEYS[1], val, 'PX', tonumber(ARGV[2]))
    return {1, fence}
end
local owner = string.sub(current, 1, sep - 1)
local fence = tonumber(string.sub(current, sep + 1))
if owner == ARGV[1] then
    redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[2]))
    return {1, fence}
end
return {0, fence}
"""

# 2. Release lease only if still owned by instance_id (graceful SIGTERM handover).
_RELEASE_LUA = """
local current = redis.call('GET', KEYS[1])
if not current then
    return 0
end
local sep = string.find(current, ':')
if not sep then
    return 0
end
local owner = string.sub(current, 1, sep - 1)
if owner == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def resolve_lease_key(service_name: str, executor_broker: str | None = None) -> str:
    if service_name.startswith("executor") or executor_broker:
        if not executor_broker:
            raise ValueError("executor_broker is required for executor lease key")
        return f"lease:executor:{executor_broker}"
    return f"lease:{service_name}"


class LeaderLease:
    """Atomic Redis leader lease supporting explicit acquire/renew/release and run loop callbacks."""

    def __init__(
        self,
        redis: Redis,
        lease_key: str | None = None,
        *,
        key: str | None = None,
        ttl_ms: int = 15000,
        instance_id: str | None = None,
    ) -> None:
        resolved_key = lease_key or key
        if not resolved_key:
            raise ValueError("lease_key (or key) must be provided")
        if ttl_ms < 3000:
            raise ValueError("LEADER_LEASE_TTL_MS must be >= 3000")

        self.redis = redis
        self.lease_key = resolved_key
        self.fence_key = f"{resolved_key}:fence"
        self.ttl_ms = ttl_ms
        self.renew_interval_s = (ttl_ms / 1000.0) / 3.0
        self.instance_id = instance_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"

        self.is_leader: bool = False
        self.fencing_token: int = 0
        self.is_handover: bool = False
        self._on_acquire_cbs: list[Callable[..., Any]] = []
        self._on_lost_cbs: list[Callable[..., Any]] = []

    @property
    def is_held(self) -> bool:
        return self.is_leader

    def on_acquire(self, cb: Callable[..., Any]) -> Callable[..., Any]:
        self._on_acquire_cbs.append(cb)
        return cb

    def on_lost(self, cb: Callable[..., Any]) -> Callable[..., Any]:
        self._on_lost_cbs.append(cb)
        return cb

    async def _fire_callbacks(self, callbacks: list[Callable[..., Any]]) -> None:
        for cb in callbacks:
            try:
                sig = inspect.signature(cb)
                if len(sig.parameters) >= 1:
                    result = cb(self.fencing_token)
                else:
                    result = cb()
                if inspect.isawaitable(result):
                    await result
            except asyncio.CancelledError:
                raise
            except (
                RedisError,
                httpx.HTTPError,
                OSError,
                TimeoutError,
                RuntimeError,
                ValueError,
                TypeError,
            ) as exc:
                logger.error("leader_callback_error", lease_key=self.lease_key, error=str(exc))

    async def acquire(self) -> bool:
        was_leader = self.is_leader
        res = await cast(
            Awaitable[Any],
            self.redis.eval(
                _ACQUIRE_LUA,
                2,
                self.lease_key,
                self.fence_key,
                self.instance_id,
                str(self.ttl_ms),
            ),
        )
        acquired = bool(res[0])
        token = int(res[1])
        if acquired:
            self.is_leader = True
            self.fencing_token = token
            if not was_leader:
                logger.info(
                    "leader_lease_acquired",
                    lease_key=self.lease_key,
                    fencing_token=self.fencing_token,
                    instance_id=self.instance_id,
                )
                await self._fire_callbacks(self._on_acquire_cbs)
        else:
            self.is_leader = False
            if was_leader:
                logger.error(
                    "leader_lease_lost",
                    lease_key=self.lease_key,
                    instance_id=self.instance_id,
                )
                await self._fire_callbacks(self._on_lost_cbs)
        return acquired

    async def renew(self) -> bool:
        return await self.acquire()

    async def release(self, *, handover: bool = True) -> bool:
        if handover:
            self.is_handover = True
        try:
            released = await cast(
                Awaitable[Any],
                self.redis.eval(_RELEASE_LUA, 1, self.lease_key, self.instance_id),
            )
            if released:
                logger.info(
                    "leader_lease_released",
                    lease_key=self.lease_key,
                    instance_id=self.instance_id,
                    handover=self.is_handover,
                )
            return bool(released)
        finally:
            self.is_leader = False

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        event = stop_event or asyncio.Event()
        try:
            while not event.is_set():
                try:
                    await self.acquire()
                except asyncio.CancelledError:
                    raise
                except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                    logger.error(
                        "leader_lease_renew_error",
                        lease_key=self.lease_key,
                        error=str(exc),
                    )
                    if self.is_leader:
                        self.is_leader = False
                        await self._fire_callbacks(self._on_lost_cbs)

                try:
                    await asyncio.wait_for(event.wait(), timeout=self.renew_interval_s)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            self.is_handover = True
            try:
                await self.release(handover=True)
            except (RedisError, OSError, TimeoutError) as exc:
                logger.warning(
                    "leader_lease_release_on_cancel_failed",
                    lease_key=self.lease_key,
                    error=str(exc),
                )
            raise
        else:
            await self.release(handover=True)


LeaderElector = LeaderLease


class LeaderLeaseSupervisor:
    """Supervises background worker coroutines so they run ONLY while holding the Redis lease.

    Crucial Cloud Invariant:
    When `stop()` is called during FastAPI lifespan shutdown (SIGTERM on rolling deploy),
    `is_handover` is set to True BEFORE canceling worker tasks and releasing the lease.
    Executors check `supervisor.is_handover` and MUST NOT trigger 'auto-cancel open orders
    on disconnect' during a deploy handover.
    """

    def __init__(
        self,
        redis: Redis,
        lease_key: str,
        ttl_ms: int = 15000,
        worker_factory: Callable[[int], list[Awaitable[None]]] | None = None,
    ) -> None:
        if ttl_ms < 3000:
            raise ValueError("LEADER_LEASE_TTL_MS must be >= 3000")
        self.redis = redis
        self.lease_key = lease_key
        self.fence_key = f"{lease_key}:fence"
        self.ttl_ms = ttl_ms
        self.renew_interval_s = (ttl_ms / 1000.0) / 3.0
        self.instance_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._worker_factory = worker_factory

        self.is_leader: bool = False
        self.fencing_token: int = 0
        self.is_handover: bool = False
        self._stop_event = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._worker_tasks: list[asyncio.Task[None]] = []

    @property
    def is_held(self) -> bool:
        return self.is_leader

    async def start(self) -> None:
        self._loop_task = asyncio.create_task(
            self._lease_loop(), name=f"lease-loop:{self.lease_key}"
        )

    async def stop(self) -> None:
        """Graceful SIGTERM handover: stop workers, drain briefly, release lease."""
        self.is_handover = True
        self._stop_event.set()
        if self._loop_task is not None:
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
        await self._cancel_workers(reason="sigterm_handover")
        try:
            await cast(
                Awaitable[Any],
                self.redis.eval(_RELEASE_LUA, 1, self.lease_key, self.instance_id),
            )
            logger.info(
                "leader_lease_released_handover",
                lease_key=self.lease_key,
                instance_id=self.instance_id,
            )
        except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
            logger.warning(
                "leader_lease_release_failed",
                lease_key=self.lease_key,
                error=str(exc),
            )
        finally:
            self.is_leader = False

    async def _lease_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                res = await cast(
                    Awaitable[Any],
                    self.redis.eval(
                        _ACQUIRE_LUA,
                        2,
                        self.lease_key,
                        self.fence_key,
                        self.instance_id,
                        str(self.ttl_ms),
                    ),
                )
                acquired = bool(res[0])
                token = int(res[1])
                if acquired and not self.is_leader:
                    self.is_leader = True
                    self.fencing_token = token
                    logger.info(
                        "leader_lease_acquired",
                        lease_key=self.lease_key,
                        fencing_token=self.fencing_token,
                        instance_id=self.instance_id,
                    )
                    self._spawn_workers()
                elif acquired and self.is_leader:
                    self.fencing_token = token
                elif not acquired and self.is_leader:
                    logger.error(
                        "leader_lease_lost",
                        lease_key=self.lease_key,
                        instance_id=self.instance_id,
                    )
                    self.is_leader = False
                    await self._cancel_workers(reason="lease_lost")
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                logger.error("leader_lease_renew_error", lease_key=self.lease_key, error=str(exc))
                if self.is_leader:
                    self.is_leader = False
                    await self._cancel_workers(reason="redis_unreachable")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.renew_interval_s)
            except TimeoutError:
                pass

    def _spawn_workers(self) -> None:
        if self._worker_factory is None:
            return

        async def _run(awaitable: Awaitable[None]) -> None:
            await awaitable

        coros = self._worker_factory(self.fencing_token)
        self._worker_tasks = [asyncio.create_task(_run(c)) for c in coros]

    async def _cancel_workers(self, reason: str) -> None:
        if not self._worker_tasks:
            return
        logger.info(
            "canceling_leader_workers",
            lease_key=self.lease_key,
            reason=reason,
            count=len(self._worker_tasks),
        )
        for task in self._worker_tasks:
            task.cancel()
        await asyncio.gather(*self._worker_tasks, return_exceptions=True)
        self._worker_tasks.clear()
