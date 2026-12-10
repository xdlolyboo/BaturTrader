"""Admin HTTP security hardening: constant-time Bearer auth, rate limiter, /healthz & /readyz."""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError


def assert_ops_token_configured(token: str | None = None) -> str:
    """Fail closed if OPS_CONTROL_TOKEN is empty at service startup."""
    resolved = os.environ.get("OPS_CONTROL_TOKEN", "") if token is None else token
    if not resolved.strip():
        raise RuntimeError(
            "OPS_CONTROL_TOKEN must be configured and non-empty (fail-closed admin security)"
        )
    return resolved


def configure_fastapi_docs_kwargs(docs_enabled: bool | None = None) -> dict[str, Any]:
    """Return FastAPI kwargs disabling /docs, /redoc, /openapi.json when DOCS_ENABLED=false."""
    if docs_enabled is None:
        raw = os.environ.get("DOCS_ENABLED", "false").strip().lower()
        enabled = raw in {"1", "true", "yes", "on"}
    else:
        enabled = docs_enabled
    if enabled:
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if not auth_header:
        return None
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _constant_time_verify(provided: str | None, expected: str) -> bool:
    if not expected or not provided:
        return False
    return secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


async def verify_ops_token(request: Request) -> str:
    """FastAPI dependency validating `Authorization: Bearer <OPS_CONTROL_TOKEN>`."""
    expected = os.environ.get("OPS_CONTROL_TOKEN", "")
    provided = _extract_bearer_token(request)
    if not _constant_time_verify(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthorized",
        )
    assert provided is not None
    return provided


class TokenBucketRateLimiter:
    """Per-IP token-bucket rate limiter returning 429 when capacity is exhausted."""

    def __init__(
        self,
        rate_per_minute: int,
        *,
        max_tracked_ips: int = 4096,
    ) -> None:
        if rate_per_minute <= 0:
            raise ValueError("rate_per_minute must be > 0")
        self.capacity = float(rate_per_minute)
        self.refill_per_sec = float(rate_per_minute) / 60.0
        self.max_tracked_ips = max_tracked_ips
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, client_ip: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        if len(self._buckets) >= self.max_tracked_ips and client_ip not in self._buckets:
            # Evict oldest entry to stay bounded
            oldest_key = min(self._buckets, key=lambda k: self._buckets[k][1])
            self._buckets.pop(oldest_key, None)

        tokens, last_ts = self._buckets.get(client_ip, (self.capacity, ts))
        elapsed = max(0.0, ts - last_ts)
        tokens = min(self.capacity, tokens + elapsed * self.refill_per_sec)
        if tokens < 1.0:
            self._buckets[client_ip] = (tokens, ts)
            return False
        self._buckets[client_ip] = (tokens - 1.0, ts)
        return True


def _client_ip_from_request(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def create_rate_limit_dependency(
    rate_per_minute: int,
    *,
    limiter: TokenBucketRateLimiter | None = None,
) -> Callable[[Request], Awaitable[None]]:
    bucket = limiter or TokenBucketRateLimiter(rate_per_minute)

    async def _rate_limit(request: Request) -> None:
        ip = _client_ip_from_request(request)
        if not bucket.allow(ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="rate_limit_exceeded",
            )

    return _rate_limit


def create_bearer_dependency(
    expected_token: str | None = None,
    *,
    rate_limit_per_minute: int | None = None,
    rate_limiter: TokenBucketRateLimiter | None = None,
) -> Callable[[Request], Awaitable[str]]:
    """Create a constant-time Bearer dependency with optional explicit token & rate limit."""
    limiter = rate_limiter
    if limiter is None and rate_limit_per_minute is not None:
        limiter = TokenBucketRateLimiter(rate_limit_per_minute)

    async def _dependency(request: Request) -> str:
        expected = (
            os.environ.get("OPS_CONTROL_TOKEN", "")
            if expected_token is None
            else expected_token
        )
        provided = _extract_bearer_token(request)
        if not _constant_time_verify(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="unauthorized",
            )
        if limiter is not None:
            ip = _client_ip_from_request(request)
            if not limiter.allow(ip):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="rate_limit_exceeded",
                )
        assert provided is not None
        return provided

    return _dependency


# Pre-configured rate-limit dependencies matching §8.2
rate_limit_get = create_rate_limit_dependency(60)
rate_limit_post = create_rate_limit_dependency(10)
rate_limit_conncheck = create_rate_limit_dependency(10)


def _read_leader_state(leader_state: Any) -> tuple[bool, int]:
    if leader_state is None:
        return (False, 0)
    if callable(leader_state):
        res = leader_state()
        return (bool(res[0]), int(res[1]))
    is_leader = bool(getattr(leader_state, "is_leader", False))
    token = int(getattr(leader_state, "fencing_token", 0))
    return (is_leader, token)


def create_health_router(
    service_name: str,
    *,
    redis_check: Callable[[], Awaitable[bool]] | None = None,
    db_check: Callable[[], Awaitable[bool]] | None = None,
    leader_state: Any | None = None,
    expected_token: str | None = None,
    require_readyz_auth: bool = True,
) -> APIRouter:
    """Create standard unauthenticated `/healthz` and hardened `/readyz` router."""
    router = APIRouter()
    auth_dep = create_bearer_dependency(expected_token=expected_token, rate_limit_per_minute=60)
    readyz_deps = [Depends(auth_dep)] if require_readyz_auth else [Depends(rate_limit_get)]

    @router.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz", dependencies=readyz_deps)
    async def readyz() -> JSONResponse:
        redis_ok = True
        db_ok = True
        if redis_check is not None:
            try:
                redis_ok = bool(await redis_check())
            except (RedisError, OSError, TimeoutError, RuntimeError, ValueError):
                redis_ok = False
        if db_check is not None:
            try:
                db_ok = bool(await db_check())
            except (asyncpg.PostgresError, OSError, TimeoutError, RuntimeError, ValueError):
                db_ok = False

        leader, fencing_token = _read_leader_state(leader_state)
        ready = redis_ok and db_ok
        payload = {
            "ready": ready,
            "leader": leader,
            "service": service_name,
            "fencing_token": fencing_token,
            "redis_ok": redis_ok,
            "db_ok": db_ok,
        }
        return JSONResponse(
            status_code=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload,
        )

    return router
