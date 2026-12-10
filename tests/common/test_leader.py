"""Offline unit tests for common.leader using fakeredis[lua]."""

from __future__ import annotations

import asyncio

import fakeredis.aioredis
import pytest

from common.leader import (
    LeaderElector,
    LeaderLease,
    LeaderLeaseSupervisor,
    resolve_lease_key,
)


def test_resolve_lease_key() -> None:
    assert resolve_lease_key("ingest") == "lease:ingest"
    assert resolve_lease_key("engine") == "lease:engine"
    assert resolve_lease_key("executor-okx", "okx_demo") == "lease:executor:okx_demo"
    with pytest.raises(ValueError):
        resolve_lease_key("executor-okx")


async def test_leader_lease_acquire_renew_contend_release() -> None:
    assert LeaderElector is LeaderLease
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)

    lease_a = LeaderLease(redis, key="lease:engine", ttl_ms=5000, instance_id="inst-a")
    lease_b = LeaderLease(redis, lease_key="lease:engine", ttl_ms=5000, instance_id="inst-b")

    acquired_tokens: list[int] = []
    lost_events: list[int] = []
    lease_a.on_acquire(lambda tok: acquired_tokens.append(tok))
    lease_a.on_lost(lambda tok: lost_events.append(tok))

    assert await lease_a.acquire() is True
    assert lease_a.is_held is True
    assert lease_a.is_leader is True
    assert lease_a.fencing_token == 1
    assert acquired_tokens == [1]

    # Second contender cannot acquire while A holds lease
    assert await lease_b.acquire() is False
    assert lease_b.is_held is False

    # Renew keeps same fencing token
    assert await lease_a.renew() is True
    assert lease_a.fencing_token == 1

    # Graceful release marks handover and allows B to acquire token 2
    assert await lease_a.release() is True
    assert lease_a.is_handover is True
    assert lease_a.is_held is False

    assert await lease_b.acquire() is True
    assert lease_b.fencing_token == 2

    # If A tries to renew while B holds it, A loses and triggers on_lost
    lease_a.is_leader = True
    assert await lease_a.renew() is False
    assert lease_a.is_held is False
    assert len(lost_events) == 1


async def test_leader_lease_supervisor_handover() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    worker_started = asyncio.Event()
    worker_cancelled = asyncio.Event()

    async def worker(token: int) -> None:
        assert token >= 1
        worker_started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            worker_cancelled.set()
            raise

    sup = LeaderLeaseSupervisor(
        redis,
        "lease:executor:okx_demo",
        ttl_ms=3000,
        worker_factory=lambda token: [worker(token)],
    )
    await sup.start()
    await asyncio.wait_for(worker_started.wait(), timeout=2.0)
    assert sup.is_leader is True
    assert sup.is_handover is False

    await sup.stop()
    assert sup.is_handover is True
    assert sup.is_leader is False
    assert worker_cancelled.is_set()
    assert await redis.get("lease:executor:okx_demo") is None
