"""Tests for /kill 4-venue fan-out, /kill_venue 1-venue isolation, /pause, and /resume."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
import respx
from tg_test_helpers import TEST_ENGINE_URL, TEST_EXECUTOR_URLS

from common.contracts import EmergencyCommand, EmergencyCommandEvent, StreamEnvelope
from telegram_gw.confirm import ConfirmChallenge
from telegram_gw.emergency import (
    execute_global_kill,
    execute_pause,
    execute_resume,
    execute_venue_kill,
)
from telegram_gw.venue import CANONICAL_VENUES, VENUE_SHORT_MAP


@pytest.mark.asyncio
@respx.mock
async def test_flatten_id_prefix_with_venue_short(
    gateway_ctx: SimpleNamespace,
) -> None:
    """Global /kill posts same event_id to all 4 executors and echoes suffixed flatten IDs."""
    event_id = "8f3c1a2e-4b55-4c1d-9a10-0c8e2b7d4411"
    expected_ids = {
        "alpaca_paper": ["kill_btcusd_8f3c1a2e_alp"],
        "binance_testnet": ["kill_btcusdt_8f3c1a2e_bin"],
        "bybit_testnet": ["kill_btcusdt_8f3c1a2e_byb"],
        "okx_demo": ["kill_btcusdt_8f3c1a2e_okx", "kill_ethusdt_8f3c1a2e_okx"],
    }

    kill_routes = {}
    for venue, base in TEST_EXECUTOR_URLS.items():
        kill_routes[venue] = respx.post(f"{base}/admin/kill").mock(
            return_value=httpx.Response(
                200,
                json={
                    "venue": venue,
                    "scope": "global",
                    "armed": True,
                    "global_armed": True,
                    "canceled": 1,
                    "flatten_submitted": len(expected_ids[venue]),
                    "flatten_client_order_ids": expected_ids[venue],
                    "errors": [],
                },
            )
        )
        respx.get(f"{base}/admin/positions").mock(
            return_value=httpx.Response(200, json={"venue": venue, "positions": []})
        )

    challenge = ConfirmChallenge(
        nonce12="a1b2c3d4e5f6",
        kind="k",
        venue="",
        user_id=111,
        chat_id=-100999,
        event_id=event_id,
        created_at_ms=1772668800000,
    )
    await execute_global_kill(
        gateway_ctx, challenge, message_id=50, poll_timeout_s=0.1, poll_interval_s=0.01
    )

    for venue in CANONICAL_VENUES:
        assert kill_routes[venue].called
        req_body = json.loads(kill_routes[venue].calls[0].request.content)
        assert req_body["event_id"] == event_id
        assert req_body["scope"] == "global"

    assert len(gateway_ctx.bot.edited) == 1
    rendered = gateway_ctx.bot.edited[0]["text"].replace("\\", "")
    for venue, ids in expected_ids.items():
        short = VENUE_SHORT_MAP[venue]
        for coid in ids:
            assert coid.endswith(f"_{short}")
            assert coid in rendered


@pytest.mark.asyncio
@respx.mock
async def test_kill_fanout_http_then_bus_with_empty_venue_field(
    gateway_ctx: SimpleNamespace,
) -> None:
    """Even if 1 executor fails/times out, /kill still publishes EmergencyCommandEvent(venue='')."""
    event_id = "8f3c1a2e-4b55-4c1d-9a10-0c8e2b7d4411"
    for venue, base in TEST_EXECUTOR_URLS.items():
        if venue == "bybit_testnet":
            respx.post(f"{base}/admin/kill").mock(
                side_effect=httpx.ReadTimeout("bybit timeout")
            )
            respx.get(f"{base}/admin/positions").mock(
                side_effect=httpx.ReadTimeout("bybit timeout")
            )
        else:
            short = VENUE_SHORT_MAP[venue]
            respx.post(f"{base}/admin/kill").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "venue": venue,
                        "scope": "global",
                        "armed": True,
                        "global_armed": True,
                        "canceled": 1,
                        "flatten_submitted": 1,
                        "flatten_client_order_ids": [f"kill_btcusdt_8f3c1a2e_{short}"],
                        "errors": [],
                    },
                )
            )
            respx.get(f"{base}/admin/positions").mock(
                return_value=httpx.Response(200, json={"venue": venue, "positions": []})
            )

    challenge = ConfirmChallenge(
        nonce12="a1b2c3d4e5f6",
        kind="k",
        venue="",
        user_id=111,
        chat_id=-100999,
        event_id=event_id,
        created_at_ms=1772668800000,
    )
    await execute_global_kill(
        gateway_ctx, challenge, message_id=51, poll_timeout_s=0.01, poll_interval_s=0.01
    )

    entries = await gateway_ctx.redis.xrange("control.emergency")
    assert len(entries) == 1
    _msg_id, fields = entries[0]
    env = StreamEnvelope.model_validate(fields)
    event = env.unwrap()
    assert isinstance(event, EmergencyCommandEvent)
    assert event.command == EmergencyCommand.KILL
    assert event.venue == ""
    assert event.event_id == event_id

    assert await gateway_ctx.redis.get("ops:engine:paused") == "1"
    assert await gateway_ctx.redis.get("ops:kill:global") == "1"

    rendered = gateway_ctx.bot.edited[0]["text"].replace("\\", "")
    assert "bybit_testnet: HTTP error (ReadTimeout)" in rendered
    assert "kill_btcusdt_8f3c1a2e_okx" in rendered


@pytest.mark.asyncio
@respx.mock
async def test_kill_venue_single_http_no_bus(
    gateway_ctx: SimpleNamespace,
) -> None:
    """/kill_venue okx calls ONLY okx_demo with scope='venue' and writes 0 bus entries."""
    okx_post = respx.post(f"{TEST_EXECUTOR_URLS['okx_demo']}/admin/kill").mock(
        return_value=httpx.Response(
            200,
            json={
                "venue": "okx_demo",
                "scope": "venue",
                "armed": True,
                "global_armed": False,
                "canceled": 2,
                "flatten_submitted": 1,
                "flatten_client_order_ids": ["kill_btcusdt_12345678_okx"],
                "errors": [],
            },
        )
    )
    okx_pos = respx.get(f"{TEST_EXECUTOR_URLS['okx_demo']}/admin/positions").mock(
        return_value=httpx.Response(200, json={"venue": "okx_demo", "positions": []})
    )

    other_routes = []
    for venue in ("alpaca_paper", "binance_testnet", "bybit_testnet"):
        other_routes.append(respx.post(f"{TEST_EXECUTOR_URLS[venue]}/admin/kill"))
        other_routes.append(respx.get(f"{TEST_EXECUTOR_URLS[venue]}/admin/positions"))

    challenge = ConfirmChallenge(
        nonce12="112233445566",
        kind="v",
        venue="okx_demo",
        user_id=111,
        chat_id=-100999,
        event_id="12345678-4b55-4c1d-9a10-0c8e2b7d4411",
        created_at_ms=1772668800000,
    )
    await execute_venue_kill(
        gateway_ctx, challenge, message_id=52, poll_timeout_s=0.1, poll_interval_s=0.01
    )

    assert okx_post.called
    assert okx_pos.called
    assert json.loads(okx_post.calls[0].request.content)["scope"] == "venue"
    for route in other_routes:
        assert not route.called

    assert await gateway_ctx.redis.xlen("control.emergency") == 0
    assert await gateway_ctx.redis.get("ops:kill:global") is None

    rendered = gateway_ctx.bot.edited[0]["text"].replace("\\", "")
    assert "kill_btcusdt_12345678_okx" in rendered
    assert "Other three paper books untouched" in rendered


@pytest.mark.asyncio
@respx.mock
async def test_pause_and_resume_guards(gateway_ctx: SimpleNamespace) -> None:
    """/pause publishes PAUSE(venue=''); /resume blocks if global kill armed, else resumes."""
    pause_challenge = ConfirmChallenge(
        nonce12="aabbccddeeff",
        kind="p",
        venue="",
        user_id=111,
        chat_id=-100999,
        event_id="aaaaaaaa-4b55-4c1d-9a10-0c8e2b7d4411",
        created_at_ms=1772668800000,
    )
    await execute_pause(gateway_ctx, pause_challenge, message_id=60)
    assert await gateway_ctx.redis.get("ops:engine:paused") == "1"

    # Mock engine + executors with okx_demo venue-armed only
    respx.get(f"{TEST_ENGINE_URL}/healthz").mock(
        return_value=httpx.Response(200, json={"status": "ok", "ok": True, "killed": False})
    )
    for venue, base in TEST_EXECUTOR_URLS.items():
        respx.get(f"{base}/admin/kill-switch").mock(
            return_value=httpx.Response(
                200,
                json={
                    "venue": venue,
                    "armed": venue == "okx_demo",
                    "venue_armed": venue == "okx_demo",
                    "global_armed": False,
                },
            )
        )

    resumed_text = (await execute_resume(gateway_ctx, user_id=111, chat_id=-100999)).replace("\\", "")
    assert "Trading resumed" in resumed_text
    assert "Still armed (venue kill): okx_demo" in resumed_text
    assert await gateway_ctx.redis.get("ops:engine:paused") == "0"

    # Now set ops:kill:global=1 -> /resume must refuse
    await gateway_ctx.redis.set("ops:kill:global", "1")
    blocked_text = (await execute_resume(gateway_ctx, user_id=111, chat_id=-100999)).replace("\\", "")
    assert "RESUME blocked" in blocked_text
