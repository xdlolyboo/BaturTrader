"""Tests for Locked Option A kill isolation, 1.0s MGET poller, and 5.0s fail-closed Redis."""

from __future__ import annotations

import pytest

from common.contracts import (
    CommandTarget,
    EmergencyCommand,
    EmergencyCommandEvent,
    ExecutionReportEvent,
    OrderStatus,
)
from common.leader import LeaderElector
from engine.control.emergency import EmergencyController
from engine.domain.enums import VenueId
from engine.loop.engine import EngineLoop


@pytest.mark.asyncio
async def test_risk_kill_switch_per_venue_vs_global_isolation(engine_loop, fake_redis) -> None:
    """Verifies Locked Option A: RISK_KILL_SWITCH on Bybit with only risk:kill_switch:bybit_testnet
    armed halts ONLY bybit_testnet; okx_demo, binance_testnet, and alpaca_paper stay active.
    """
    await fake_redis.set("risk:kill_switch:bybit_testnet", "1")
    await fake_redis.delete("risk:kill_switch")

    report = ExecutionReportEvent(
        event_id="22222222-2222-5222-8222-000000000001",
        client_order_id="00000000-0000-5000-8000-000000000001",
        venue="bybit_testnet",
        symbol="BTC/USDT",
        status=OrderStatus.REJECTED,
        filled_qty="0",
        remaining_qty="0",
        reject_reason="RISK_KILL_SWITCH",
        timestamp_ms=1_772_668_860_000,
    )

    await engine_loop.ctrl.on_execution_report(report, VenueId.BYBIT_TESTNET)

    assert engine_loop.ctrl.killed is False
    assert engine_loop.lanes[VenueId.BYBIT_TESTNET].halted is True
    assert engine_loop.ctrl.allows_new_orders_for(VenueId.BYBIT_TESTNET) is False
    assert engine_loop.ctrl.allows_new_orders_for(VenueId.OKX_DEMO) is True
    assert engine_loop.ctrl.allows_new_orders_for(VenueId.BINANCE_TESTNET) is True
    assert engine_loop.ctrl.allows_new_orders_for(VenueId.ALPACA_PAPER) is True

    # Non-kill rejects (RISK_NO_SHORT, RISK_PAUSED) never halt or kill
    non_kill = report.model_copy(
        update={
            "event_id": "22222222-2222-5222-8222-000000000002",
            "venue": "okx_demo",
            "reject_reason": "RISK_NO_SHORT",
        }
    )
    await engine_loop.ctrl.on_execution_report(non_kill, VenueId.OKX_DEMO)
    assert engine_loop.lanes[VenueId.OKX_DEMO].halted is False
    assert engine_loop.ctrl.killed is False

    # Now arm global risk:kill_switch -> all 4 lanes must halt
    await fake_redis.set("risk:kill_switch", "1")
    await engine_loop.ctrl.on_execution_report(report, VenueId.BYBIT_TESTNET)
    assert engine_loop.ctrl.killed is True
    for venue in VenueId:
        assert engine_loop.ctrl.allows_new_orders_for(venue) is False


@pytest.mark.asyncio
async def test_poll_kill_keys_once_and_emergency_commands(engine_loop, fake_redis) -> None:
    await fake_redis.set("risk:kill_switch:binance_testnet", "1")
    await engine_loop.ctrl.poll_kill_keys_once()

    assert engine_loop.ctrl.killed is False
    assert engine_loop.lanes[VenueId.BINANCE_TESTNET].halted is True
    assert engine_loop.lanes[VenueId.ALPACA_PAPER].halted is False

    # Clearing venue key unhalts it on next poll
    await fake_redis.delete("risk:kill_switch:binance_testnet")
    await engine_loop.ctrl.poll_kill_keys_once()
    assert engine_loop.lanes[VenueId.BINANCE_TESTNET].halted is False

    # PAUSE -> RESUME cycle
    pause_cmd = EmergencyCommandEvent(
        event_id="33333333-3333-5333-8333-000000000001",
        timestamp_ms=1_772_668_860_000,
        command=EmergencyCommand.PAUSE,
        target=CommandTarget.ENGINE,
        requested_by_user_id="ops-1",
        chat_id="chat-1",
    )
    await engine_loop.handle_emergency(pause_cmd)
    assert engine_loop.ctrl.paused is True
    assert await fake_redis.get("ops:engine:paused") == "1"

    resume_cmd = pause_cmd.model_copy(
        update={
            "event_id": "33333333-3333-5333-8333-000000000002",
            "command": EmergencyCommand.RESUME,
        }
    )
    await engine_loop.handle_emergency(resume_cmd)
    assert engine_loop.ctrl.paused is False

    # Global KILL cannot be cleared by RESUME
    kill_cmd = pause_cmd.model_copy(
        update={
            "event_id": "33333333-3333-5333-8333-000000000003",
            "command": EmergencyCommand.KILL,
        }
    )
    await engine_loop.handle_emergency(kill_cmd)
    assert engine_loop.ctrl.killed is True

    resume_after_kill = pause_cmd.model_copy(
        update={
            "event_id": "33333333-3333-5333-8333-000000000004",
            "command": EmergencyCommand.RESUME,
        }
    )
    await engine_loop.handle_emergency(resume_after_kill)
    assert engine_loop.ctrl.killed is True
    assert engine_loop.ctrl.paused is True


@pytest.mark.asyncio
async def test_redis_outage_fail_closed(engine_settings, fake_redis, fake_db_pool) -> None:
    """When Redis MGET fails for > 5.0s, redis_degraded flips True and halts all 4 lanes."""
    now = [100.0]

    def fake_clock() -> float:
        return now[0]

    leader = LeaderElector(fake_redis, key="lease:engine", ttl_ms=15_000, instance_id="fc-1")
    await leader.acquire()
    loop = EngineLoop(
        settings=engine_settings,
        redis_client=fake_redis,
        db_pool=fake_db_pool,  # type: ignore[arg-type]
        leader=leader,
        clock=fake_clock,
    )
    ctrl: EmergencyController = loop.ctrl

    async def broken_mget(_keys):
        raise ConnectionError("redis unreachable")

    orig_mget = fake_redis.mget
    fake_redis.mget = broken_mget  # type: ignore[method-assign]

    # At +2.0s (< 5.0s) still not degraded
    now[0] = 102.0
    await ctrl.poll_kill_keys_once()
    assert ctrl.redis_degraded is False
    assert ctrl.allows_new_orders_for(VenueId.OKX_DEMO) is True

    # At +5.1s (>= 5.0s) fail-closed engages across all 4 lanes
    now[0] = 105.1
    await ctrl.poll_kill_keys_once()
    assert ctrl.redis_degraded is True
    for venue in VenueId:
        assert ctrl.allows_new_orders_for(venue) is False

    # Recovery when Redis mget succeeds again
    fake_redis.mget = orig_mget  # type: ignore[method-assign]
    now[0] = 106.0
    await ctrl.poll_kill_keys_once()
    assert ctrl.redis_degraded is False
    for venue in VenueId:
        assert ctrl.allows_new_orders_for(venue) is True
