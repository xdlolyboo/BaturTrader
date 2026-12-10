"""Per-request paper/sandbox host guard and OKX simulated-trading header injector."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

import httpx
import websockets
from websockets.asyncio.client import ClientConnection

_UNSET = object()

ALLOWED_PAPER_HOSTS: dict[str, frozenset[str]] = {
    "alpaca_paper": frozenset(
        {
            "paper-api.alpaca.markets",
            "stream.data.alpaca.markets",
            "data.alpaca.markets",
        }
    ),
    "binance_testnet": frozenset(
        {
            "testnet.binance.vision",
            "stream.testnet.binance.vision",
            "ws-api.testnet.binance.vision",
        }
    ),
    "bybit_testnet": frozenset(
        {
            "api-testnet.bybit.com",
            "stream-testnet.bybit.com",
        }
    ),
    "okx_demo": frozenset(
        {
            "openapi.okx.com",
            "wspap.okx.com",
        }
    ),
    "coingecko": frozenset(
        {
            "api.coingecko.com",
            "pro-api.coingecko.com",
        }
    ),
}

FORBIDDEN_PRODUCTION_HOSTS: frozenset[str] = frozenset(
    {
        "api.alpaca.markets",
        "api.binance.com",
        "api1.binance.com",
        "api2.binance.com",
        "api3.binance.com",
        "stream.binance.com",
        "ws-api.binance.com",
        "fapi.binance.com",
        "dapi.binance.com",
        "testnet.binancefuture.com",
        "api.bybit.com",
        "stream.bybit.com",
        "api-demo.bybit.com",
        "ws.okx.com",
        "wsaws.okx.com",
    }
)

_TARGET_ALIASES: dict[str, str] = {
    "alpaca_paper": "alpaca_paper",
    "alpaca": "alpaca_paper",
    "binance_testnet": "binance_testnet",
    "binance": "binance_testnet",
    "bybit_testnet": "bybit_testnet",
    "bybit": "bybit_testnet",
    "okx_demo": "okx_demo",
    "okx": "okx_demo",
    "coingecko": "coingecko",
}

# Compatibility aliases
ALLOWED_HOSTS_BY_VENUE = ALLOWED_PAPER_HOSTS
FORBIDDEN_HOSTS = FORBIDDEN_PRODUCTION_HOSTS


class PaperGateViolationError(RuntimeError):
    """Raised immediately when TRADING_MODE != paper or a non-sandbox URL is dialed."""


PaperGateError = PaperGateViolationError


def normalize_target(target: str) -> str:
    """Normalize venue IDs and short source names to canonical paper_gate target."""
    key = target.strip().lower()
    normalized = _TARGET_ALIASES.get(key)
    if normalized is None:
        raise PaperGateViolationError(f"Unknown paper_gate target {target!r}")
    return normalized


def assert_paper_trading_mode(trading_mode: str | None = None) -> None:
    mode = (
        os.environ.get("TRADING_MODE", "").strip()
        if trading_mode is None
        else trading_mode.strip()
    )
    if mode != "paper":
        raise PaperGateViolationError(
            f"P0 SAFETY GATE: TRADING_MODE must be 'paper', got {mode!r}. Refusing to proceed."
        )


def _check_okx_simulated_flag(
    okx_simulated_trading: Any = _UNSET,
    *,
    require_okx_simulated_env: bool = False,
) -> None:
    if okx_simulated_trading is not _UNSET:
        if str(okx_simulated_trading).strip() != "1":
            raise PaperGateViolationError(
                "P0 SAFETY GATE: OKX_SIMULATED_TRADING='1' is required for okx_demo"
            )
    elif require_okx_simulated_env and os.environ.get("OKX_SIMULATED_TRADING", "").strip() != "1":
        raise PaperGateViolationError(
            "P0 SAFETY GATE: OKX_SIMULATED_TRADING='1' is required for okx_demo"
        )


def assert_url_allowed(
    url: str,
    target: str,
    *,
    require_okx_simulated_env: bool = False,
    trading_mode: str | None = None,
    okx_simulated_trading: Any = _UNSET,
) -> str:
    """Validate scheme, hostname, and OKX demo constraints for a REST or WS URL."""
    assert_paper_trading_mode(trading_mode)
    norm_target = normalize_target(target)

    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https", "ws", "wss"}:
        raise PaperGateViolationError(f"Unsupported or missing URL scheme in {url!r}")

    host = (parsed.hostname or "").lower()
    if not host:
        raise PaperGateViolationError(f"URL missing hostname: {url!r}")

    if host in FORBIDDEN_PRODUCTION_HOSTS:
        raise PaperGateViolationError(
            f"P0 SAFETY GATE: Forbidden live/unsupported host {host!r} for target {norm_target!r}"
        )

    allowed = ALLOWED_PAPER_HOSTS[norm_target]
    if host not in allowed:
        raise PaperGateViolationError(
            f"P0 SAFETY GATE: Host {host!r} is not in allowlist {sorted(allowed)} for {norm_target!r}"
        )

    if norm_target == "okx_demo":
        if scheme in {"ws", "wss"}:
            if host != "wspap.okx.com":
                raise PaperGateViolationError(
                    f"OKX demo WebSocket must use wspap.okx.com, got {host!r}"
                )
            if not parsed.path.startswith(("/ws/v5/public", "/ws/v5/business", "/ws/v5/private")):
                raise PaperGateViolationError(
                    f"Unexpected OKX demo WS path {parsed.path!r}"
                )
        if parsed.path.startswith("/ws/v5/private"):
            _check_okx_simulated_flag(
                okx_simulated_trading,
                require_okx_simulated_env=True,
            )
        else:
            _check_okx_simulated_flag(
                okx_simulated_trading,
                require_okx_simulated_env=require_okx_simulated_env,
            )

    return url


class PaperGateAsyncTransport(httpx.AsyncBaseTransport):
    """Wraps httpx.AsyncHTTPTransport to enforce paper host allowlist on every request
    and inject `x-simulated-trading: 1` on OKX demo requests.
    """

    def __init__(
        self,
        target: str,
        *,
        require_okx_simulated_env: bool = False,
        inner: httpx.AsyncBaseTransport | None = None,
        trading_mode: str | None = None,
        okx_simulated_trading: Any = _UNSET,
    ) -> None:
        assert_paper_trading_mode(trading_mode)
        norm_target = normalize_target(target)
        if norm_target == "okx_demo":
            _check_okx_simulated_flag(
                okx_simulated_trading,
                require_okx_simulated_env=require_okx_simulated_env,
            )
        self.target = norm_target
        self.require_okx_simulated_env = require_okx_simulated_env
        self._trading_mode = trading_mode
        self._okx_simulated_trading = okx_simulated_trading
        self._inner = inner or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert_url_allowed(
            str(request.url),
            self.target,
            require_okx_simulated_env=self.require_okx_simulated_env,
            trading_mode=self._trading_mode,
            okx_simulated_trading=self._okx_simulated_trading,
        )
        if self.target == "okx_demo":
            request.headers["x-simulated-trading"] = "1"
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class PaperGateTransport(PaperGateAsyncTransport):
    """Compatibility transport supporting both Agent 1 kwargs and Agent 4 positional/keyword args."""

    def __init__(
        self,
        venue: str | None = None,
        trading_mode: str | None = None,
        okx_simulated_trading: Any = _UNSET,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        target: str | None = None,
        require_okx_simulated_env: bool = False,
    ) -> None:
        resolved_target = target if target is not None else venue
        if not resolved_target:
            raise PaperGateViolationError("venue or target must be provided to PaperGateTransport")
        super().__init__(
            target=resolved_target,
            require_okx_simulated_env=require_okx_simulated_env,
            inner=inner,
            trading_mode=trading_mode,
            okx_simulated_trading=okx_simulated_trading,
        )


def create_guarded_http_client(
    target: str,
    *,
    require_okx_simulated_env: bool = False,
    timeout: float = 10.0,
    inner: httpx.AsyncBaseTransport | None = None,
    **client_kwargs: Any,
) -> httpx.AsyncClient:
    transport = PaperGateAsyncTransport(
        target=target,
        require_okx_simulated_env=require_okx_simulated_env,
        inner=inner,
    )
    client_kwargs.pop("follow_redirects", None)
    return httpx.AsyncClient(
        transport=transport,
        timeout=timeout,
        follow_redirects=False,
        **client_kwargs,
    )


guarded_async_client = create_guarded_http_client


def validate_ws_url(
    venue: str,
    trading_mode: str,
    ws_url: str,
    okx_simulated_trading: str = "",
) -> str:
    """Validate a WebSocket URL for a venue under paper mode (Agent 4 compatibility)."""
    norm_target = normalize_target(venue)
    sim_arg: Any = _UNSET
    if norm_target == "okx_demo":
        parsed = urlparse(ws_url)
        if okx_simulated_trading != "" or parsed.path.startswith("/ws/v5/private"):
            sim_arg = okx_simulated_trading
    return assert_url_allowed(
        ws_url,
        norm_target,
        trading_mode=trading_mode,
        okx_simulated_trading=sim_arg,
    )


@asynccontextmanager
async def guarded_ws_connect(
    url: str,
    target: str,
    *,
    require_okx_simulated_env: bool = False,
    **kwargs: Any,
) -> AsyncIterator[ClientConnection]:
    assert_url_allowed(url, target, require_okx_simulated_env=require_okx_simulated_env)
    async with websockets.connect(url, **kwargs) as ws:
        yield ws
