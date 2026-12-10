"""FastAPI /admin/* router, Bearer auth, PnL, flatten IDs, and conncheck tests."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import fakeredis.aioredis
from conftest import (
    InMemoryExecutionWriter,
    InMemoryHeartbeatWriter,
    InMemoryOrderStore,
    InMemoryPriceRepository,
    InMemorySnapshotWriter,
    make_settings,
)
from fastapi.testclient import TestClient

from common.conncheck import ProbeResult
from executor.adapters.fake import FakeBrokerAdapter
from executor.domain import (
    ActionKind,
    ActionRecord,
    OrderState,
    OrderStatus,
    OrderType,
    Position,
    Side,
    TimeInForce,
    Venue,
)
from executor.main import ExecutorRuntime, bind_runtime_to_app, create_app


def _make_admin_client(
    venue: Venue,
    redis: fakeredis.aioredis.FakeRedis,
    *,
    adapter: FakeBrokerAdapter | None = None,
    shared_orders: dict[str, OrderState] | None = None,
) -> tuple[TestClient, InMemoryOrderStore, FakeBrokerAdapter]:
    settings = make_settings(venue)
    order_store = InMemoryOrderStore(venue, shared_orders=shared_orders)
    exec_writer = InMemoryExecutionWriter(venue, order_store)
    price_repo = InMemoryPriceRepository()
    price_repo.set_price(f"BTC/{venue.quote_currency}", venue.candle_source, Decimal(60000))
    ad = adapter or FakeBrokerAdapter(venue)
    runtime = ExecutorRuntime(
        settings=settings,
        redis=redis,
        order_store=order_store,
        exec_writer=exec_writer,
        price_repo=price_repo,
        snapshot_writer=InMemorySnapshotWriter(order_store),
        heartbeat_writer=InMemoryHeartbeatWriter(),
        adapter=ad,
    )
    app = create_app(use_lifespan=False)
    bind_runtime_to_app(app, runtime)
    return TestClient(app), order_store, ad


def test_healthz_unauthenticated_and_admin_bearer_auth_401(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    client, _, _ = _make_admin_client(Venue.OKX_DEMO, fake_redis)

    # /healthz works without auth
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    # /readyz returns status & lease fields
    r_ready = client.get("/readyz")
    assert r_ready.status_code == 200
    assert r_ready.json()["venue"] == "okx_demo"
    assert r_ready.json()["is_leader"] is False

    # All /admin/* routes require valid Bearer token
    for method, path in [
        ("GET", "/admin/account"),
        ("GET", "/admin/assets"),
        ("GET", "/admin/positions"),
        ("GET", "/admin/orders"),
        ("GET", "/admin/actions"),
        ("GET", "/admin/fills"),
        ("GET", "/admin/kill-switch"),
        ("GET", "/admin/conncheck"),
        ("POST", "/admin/kill"),
        ("POST", "/admin/kill-switch/reset"),
    ]:
        r_missing = client.request(method, path)
        assert r_missing.status_code == 401
        r_bad = client.request(
            method, path, headers={"Authorization": "Bearer wrong-token"}
        )
        assert r_bad.status_code == 401


def test_admin_account_daily_weekly_pnl_assets_positions_orders_actions(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    now = datetime.now(UTC)
    adapter = FakeBrokerAdapter(
        Venue.OKX_DEMO,
        cash=Decimal("5000.25"),
        buying_power=Decimal("4500.25"),
        realized_pnl_today=Decimal("125.50"),
        realized_pnl_week=Decimal("410.75"),
        positions=[
            Position(
                venue=Venue.OKX_DEMO,
                symbol="BTC/USDT",
                qty=Decimal("0.2"),
                avg_entry_price=Decimal(58000),
                market_price=Decimal(60000),
                market_value=Decimal(12000),
                unrealized_pnl=Decimal(400),
            )
        ],
        actions=[
            ActionRecord(
                venue=Venue.OKX_DEMO,
                timestamp=now,
                kind=ActionKind.FILL,
                symbol="BTC/USDT",
                side=Side.BUY,
                qty=Decimal("0.2"),
                price=Decimal(58000),
                fee=Decimal("1.16"),
                exec_id="okx-exec-1",
                client_order_id="3d2c9f10-6a11-5c22-9e44-aaaaaaaaaaaa",
                broker_order_id="okx-ord-1",
                status=OrderStatus.FILLED,
            ),
            ActionRecord(
                venue=Venue.OKX_DEMO,
                timestamp=now,
                kind=ActionKind.CANCEL,
                symbol="ETH/USDT",
                side=Side.BUY,
                qty=Decimal("1.0"),
                price=Decimal(3000),
                fee=Decimal(0),
                exec_id=None,
                client_order_id="3d2c9f10-6a11-5c22-9e44-bbbbbbbbbbbb",
                broker_order_id="okx-ord-2",
                status=OrderStatus.CANCELED,
                reason="USER_CANCEL",
            ),
        ],
    )
    client, store, _ = _make_admin_client(Venue.OKX_DEMO, fake_redis, adapter=adapter)
    store.orders["open-1"] = OrderState(
        order_id=str(uuid4()),
        client_order_id="3d2c9f10-6a11-5c22-9e44-cccccccccccc",
        venue_client_id="3d2c9f106a115c229e44cccccccccccc",
        broker_order_id="okx-ord-3",
        signal_id=None,
        venue=Venue.OKX_DEMO,
        symbol="BTC/USDT",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        time_in_force=TimeInForce.GTC,
        status=OrderStatus.NEW,
        ordered_qty=Decimal("0.1"),
        ordered_notional=None,
        remaining_qty=Decimal("0.1"),
        limit_price=Decimal(59000),
    )
    headers = {"Authorization": "Bearer test-ops-control-token-32bytes-minimum"}

    acct = client.get("/admin/account", headers=headers)
    assert acct.status_code == 200
    body = acct.json()
    assert body["venue"] == "okx_demo"
    assert body["quote_currency"] == "USDT"
    assert body["equity"] == "17000.25"
    assert body["realized_pnl_today"] == "125.50"
    assert body["realized_pnl_week"] == "410.75"
    assert body["unrealized_pnl"] == "400"

    assets = client.get("/admin/assets", headers=headers)
    assert assets.status_code == 200
    assert len(assets.json()["assets"]) == 2

    positions = client.get("/admin/positions", headers=headers)
    assert positions.status_code == 200
    assert positions.json()["positions"][0]["symbol"] == "BTC/USDT"

    orders = client.get("/admin/orders", headers=headers)
    assert orders.status_code == 200
    assert len(orders.json()["orders"]) == 1
    assert orders.json()["orders"][0]["type"] == "LIMIT"

    actions = client.get("/admin/actions?limit=10", headers=headers)
    assert actions.status_code == 200
    assert [a["kind"] for a in actions.json()["actions"]] == ["FILL", "CANCEL"]

    fills = client.get("/admin/fills?limit=10", headers=headers)
    assert fills.status_code == 200
    assert [a["kind"] for a in fills.json()["actions"]] == ["FILL"]


async def test_admin_kill_scope_venue_vs_global_and_no_collision_across_venues(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    headers = {"Authorization": "Bearer test-ops-control-token-32bytes-minimum"}
    shared_orders: dict[str, OrderState] = {}

    # 1. scope="venue" on okx_demo sets ONLY risk:kill_switch:okx_demo
    okx_adapter = FakeBrokerAdapter(
        Venue.OKX_DEMO,
        positions=[
            Position(
                venue=Venue.OKX_DEMO,
                symbol="BTC/USDT",
                qty=Decimal("0.25"),
                avg_entry_price=Decimal(59000),
                market_price=Decimal(60000),
                market_value=Decimal(15000),
                unrealized_pnl=Decimal(250),
            )
        ],
    )
    okx_client, _, _ = _make_admin_client(
        Venue.OKX_DEMO, fake_redis, adapter=okx_adapter, shared_orders=shared_orders
    )
    event_id = "8f3c1a2e-4b55-4a11-9c22-111111111111"
    resp = okx_client.post(
        "/admin/kill",
        headers={**headers, "X-Forwarded-For": "10.0.0.1"},
        json={"event_id": event_id, "scope": "venue", "requested_by_user_id": "op-1"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["scope"] == "venue"
    assert data["armed"] is True
    assert data["global_armed"] is False
    assert data["flatten_client_order_ids"] == ["kill_btcusdt_8f3c1a2e_okx"]
    assert await fake_redis.get("risk:kill_switch:okx_demo") == "1"
    assert await fake_redis.get("risk:kill_switch") is None

    # Reset okx_demo kill switch
    r_reset = okx_client.post(
        "/admin/kill-switch/reset",
        headers={**headers, "X-Forwarded-For": "10.0.0.2"},
        json={"reason": "test_reset"},
    )
    assert r_reset.status_code == 200
    assert r_reset.json()["armed"] is False
    assert await fake_redis.get("risk:kill_switch:okx_demo") is None

    # 2. scope="global" across ALL 4 venues with the SAME event_id -> 4 distinct client_order_ids!
    shared_orders.clear()
    global_event_id = "9a4b2c1d-7777-4888-9999-222222222222"
    expected_ids = {
        Venue.ALPACA_PAPER: "kill_btcusd_9a4b2c1d_alp",
        Venue.BINANCE_TESTNET: "kill_btcusdt_9a4b2c1d_bin",
        Venue.BYBIT_TESTNET: "kill_btcusdt_9a4b2c1d_byb",
        Venue.OKX_DEMO: "kill_btcusdt_9a4b2c1d_okx",
    }
    collected_ids: list[str] = []
    for idx, venue in enumerate(Venue):
        sym = f"BTC/{venue.quote_currency}"
        ad = FakeBrokerAdapter(
            venue,
            positions=[
                Position(
                    venue=venue,
                    symbol=sym,
                    qty=Decimal("0.1"),
                    avg_entry_price=Decimal(60000),
                    market_price=Decimal(60000),
                    market_value=Decimal(6000),
                    unrealized_pnl=Decimal(0),
                )
            ],
        )
        c, _, _ = _make_admin_client(venue, fake_redis, adapter=ad, shared_orders=shared_orders)
        r = c.post(
            "/admin/kill",
            headers={**headers, "X-Forwarded-For": f"10.0.1.{idx}"},
            json={"event_id": global_event_id, "scope": "global", "requested_by_user_id": "op-1"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["global_armed"] is True
        assert body["flatten_client_order_ids"] == [expected_ids[venue]]
        assert body["errors"] == []
        collected_ids.extend(body["flatten_client_order_ids"])

    assert len(set(collected_ids)) == 4
    assert len(shared_orders) == 4
    assert await fake_redis.get("risk:kill_switch") == "1"


def test_admin_conncheck_signed_and_unsigned(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    client, _, _ = _make_admin_client(Venue.OKX_DEMO, fake_redis)
    headers = {"Authorization": "Bearer test-ops-control-token-32bytes-minimum"}

    async def fake_runner(*, venue: Venue, adapter: object, signed: bool) -> list[ProbeResult]:
        probes = [
            ProbeResult(venue=venue.value, probe="rest_public", ok=True, ms=5),
            ProbeResult(venue=venue.value, probe="ws_public", ok=True, ms=8),
        ]
        if signed:
            probes.append(await adapter.probe_signed_rest())  # type: ignore[attr-defined]
            probes.append(await adapter.probe_private_ws())  # type: ignore[attr-defined]
        return probes

    client.app.state.conncheck_runner = fake_runner  # type: ignore[attr-defined]

    r_pub = client.get("/admin/conncheck?signed=0", headers=headers)
    assert r_pub.status_code == 200
    assert r_pub.json()["ok"] is True
    assert r_pub.json()["signed"] is False
    assert [p["probe"] for p in r_pub.json()["results"]] == ["rest_public", "ws_public"]

    r_signed = client.get("/admin/conncheck?signed=1", headers=headers)
    assert r_signed.status_code == 200
    assert r_signed.json()["ok"] is True
    assert r_signed.json()["signed"] is True
    assert [p["probe"] for p in r_signed.json()["results"]] == [
        "rest_public",
        "ws_public",
        "rest_signed",
        "ws_private",
    ]
