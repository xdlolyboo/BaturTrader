"""Offline unit tests for common.admin."""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from common.admin import (
    TokenBucketRateLimiter,
    assert_ops_token_configured,
    configure_fastapi_docs_kwargs,
    create_bearer_dependency,
    create_health_router,
    rate_limit_post,
    verify_ops_token,
)


def test_ops_token_fail_closed_and_docs_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "")
    with pytest.raises(RuntimeError):
        assert_ops_token_configured()

    monkeypatch.setenv("DOCS_ENABLED", "false")
    kwargs = configure_fastapi_docs_kwargs()
    assert kwargs == {"docs_url": None, "redoc_url": None, "openapi_url": None}


def test_token_bucket_rate_limiter() -> None:
    limiter = TokenBucketRateLimiter(2)
    assert limiter.allow("1.2.3.4", now=100.0) is True
    assert limiter.allow("1.2.3.4", now=100.0) is True
    assert limiter.allow("1.2.3.4", now=100.0) is False
    # Separate IP has its own bucket
    assert limiter.allow("5.6.7.8", now=100.0) is True
    # After 30s at 2/min, 1 token has refilled
    assert limiter.allow("1.2.3.4", now=130.0) is True


def test_healthz_readyz_and_bearer_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPS_CONTROL_TOKEN", "super-secret-ops-token-123456")
    app = FastAPI(**configure_fastapi_docs_kwargs(False))

    class DummyLeader:
        is_leader = True
        fencing_token = 7

    redis_state = {"ok": True}

    async def check_redis() -> bool:
        return redis_state["ok"]

    app.include_router(
        create_health_router(
            "executor-okx",
            redis_check=check_redis,
            leader_state=DummyLeader(),
        )
    )

    @app.get("/admin/ping", dependencies=[Depends(verify_ops_token)])
    async def ping() -> dict[str, bool]:
        return {"pong": True}

    limited_dep = create_bearer_dependency(rate_limit_per_minute=2)

    @app.post("/admin/action", dependencies=[Depends(limited_dep), Depends(rate_limit_post)])
    async def action() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)

    # /healthz is unauthenticated
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    # /docs disabled
    assert client.get("/docs").status_code == 404

    # /readyz requires Bearer
    assert client.get("/readyz").status_code == 401
    assert client.get("/readyz", headers={"Authorization": "Bearer wrong"}).status_code == 401

    ok_headers = {"Authorization": "Bearer super-secret-ops-token-123456"}
    r = client.get("/readyz", headers=ok_headers)
    assert r.status_code == 200
    assert r.json() == {
        "ready": True,
        "leader": True,
        "service": "executor-okx",
        "fencing_token": 7,
        "redis_ok": True,
        "db_ok": True,
    }

    # Degraded -> 503
    redis_state["ok"] = False
    r = client.get("/readyz", headers=ok_headers)
    assert r.status_code == 503
    assert r.json()["ready"] is False

    # /admin/ping bearer check
    assert client.get("/admin/ping").status_code == 401
    assert client.get("/admin/ping", headers=ok_headers).status_code == 200

    # Rate limiter returns 429 after capacity exhausted
    assert client.post("/admin/action", headers=ok_headers).status_code == 200
    assert client.post("/admin/action", headers=ok_headers).status_code == 200
    assert client.post("/admin/action", headers=ok_headers).status_code == 429
