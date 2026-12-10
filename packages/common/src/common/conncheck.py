"""Shared read-only connectivity tester (CLI `uv run conncheck` + FastAPI `/admin/conncheck`)."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import ssl
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import structlog
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException, Query
from websockets.exceptions import InvalidHandshake, InvalidStatus, WebSocketException

from common.admin import rate_limit_conncheck
from common.paper_gate import (
    PaperGateViolationError,
    assert_paper_trading_mode,
    create_guarded_http_client,
    guarded_ws_connect,
    normalize_target,
)

logger = structlog.get_logger(__name__)

ProbeName = Literal["rest_public", "ws_public", "rest_signed", "ws_private"]

ALL_TARGETS: tuple[str, ...] = (
    "alpaca_paper",
    "binance_testnet",
    "bybit_testnet",
    "okx_demo",
    "coingecko",
)


class ErrorCategory(str, Enum):
    NONE = ""
    SKIPPED = "skipped"
    TIMEOUT = "timeout"
    TLS = "tls"
    HTTP_403 = "http_403"
    HTTP_451_OR_GEO = "http_451_or_geo"
    WS_HANDSHAKE = "ws_handshake"
    AUTH = "auth"
    NO_FRAME = "no_frame"
    ERROR = "error"


@dataclass(slots=True)
class ProbeResult:
    venue: str
    probe: str
    ok: bool
    ms: int
    error: str = ""
    skipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_http_failure(status_code: int, body_text: str = "") -> ErrorCategory:
    lower = body_text.lower()
    if status_code == 451 or "restricted location" in lower or "eligibility" in lower:
        return ErrorCategory.HTTP_451_OR_GEO
    if status_code == 403:
        return ErrorCategory.HTTP_403
    if (
        status_code in {401, 407}
        or "invalid api-key" in lower
        or "invalid key" in lower
        or "50101" in lower
        or "10003" in lower
        or "10004" in lower
    ):
        return ErrorCategory.AUTH
    return ErrorCategory.ERROR


def classify_exception(exc: BaseException, *, stage: str = "rest") -> ErrorCategory:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
        return ErrorCategory.NO_FRAME if stage == "ws_recv" else ErrorCategory.TIMEOUT
    msg = str(exc).lower()
    if isinstance(exc, ssl.SSLError) or "ssl" in msg or "tls" in msg or "certificate" in msg:
        return ErrorCategory.TLS
    if isinstance(exc, InvalidStatus):
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", 0)
        if status_code in {401, 403, 451}:
            return classify_http_failure(status_code, msg)
        return ErrorCategory.WS_HANDSHAKE
    if isinstance(exc, InvalidHandshake) or "handshake" in msg:
        return ErrorCategory.WS_HANDSHAKE
    return ErrorCategory.ERROR


def _public_rest_url_and_headers(venue: str) -> tuple[str, dict[str, str]]:
    headers: dict[str, str] = {}
    if venue == "alpaca_paper":
        base = os.environ.get(
            "ALPACA_DATA_REST_URL", "https://data.alpaca.markets/v1beta3/crypto/us"
        ).rstrip("/")
        key = os.environ.get("ALPACA_API_KEY", "").strip()
        secret = os.environ.get("ALPACA_API_SECRET", "").strip()
        if key and secret:
            headers["APCA-API-KEY-ID"] = key
            headers["APCA-API-SECRET-KEY"] = secret
        return f"{base}/bars?symbols=BTC/USD&timeframe=1Min&limit=1", headers
    if venue == "binance_testnet":
        base = os.environ.get("BINANCE_REST_URL", "https://testnet.binance.vision/api").rstrip("/")
        return f"{base}/v3/time", headers
    if venue == "bybit_testnet":
        base = os.environ.get("BYBIT_REST_URL", "https://api-testnet.bybit.com").rstrip("/")
        return f"{base}/v5/market/time", headers
    if venue == "okx_demo":
        base = os.environ.get("OKX_REST_URL", "https://openapi.okx.com").rstrip("/")
        return f"{base}/api/v5/public/time", headers
    if venue == "coingecko":
        base = os.environ.get("COINGECKO_API_BASE", "https://api.coingecko.com/api/v3").rstrip("/")
        cg_key = os.environ.get("COINGECKO_API_KEY", "").strip()
        if cg_key:
            headers["x-cg-demo-api-key"] = cg_key
        return f"{base}/ping", headers
    raise PaperGateViolationError(f"Unknown venue: {venue!r}")


def _public_ws_target(venue: str) -> tuple[str, list[dict[str, Any]]] | None:
    if venue == "alpaca_paper":
        url = os.environ.get(
            "ALPACA_DATA_WSS_URL", "wss://stream.data.alpaca.markets/v1beta3/crypto/us"
        )
        frames: list[dict[str, Any]] = []
        key = os.environ.get("ALPACA_API_KEY", "").strip()
        secret = os.environ.get("ALPACA_API_SECRET", "").strip()
        if key and secret:
            frames.append({"action": "auth", "key": key, "secret": secret})
            frames.append({"action": "subscribe", "bars": ["BTC/USD"]})
        return url, frames
    if venue == "binance_testnet":
        url = os.environ.get("BINANCE_WS_URL", "wss://stream.testnet.binance.vision/ws")
        return url, [{"method": "SUBSCRIBE", "params": ["btcusdt@miniTicker"], "id": 1}]
    if venue == "bybit_testnet":
        url = os.environ.get(
            "BYBIT_WS_PUBLIC_URL", "wss://stream-testnet.bybit.com/v5/public/spot"
        )
        return url, [{"op": "subscribe", "args": ["tickers.BTCUSDT"]}]
    if venue == "okx_demo":
        url = os.environ.get(
            "OKX_WS_PUBLIC_URL", "wss://wspap.okx.com:8443/ws/v5/public"
        )
        return url, [{"op": "subscribe", "args": [{"channel": "tickers", "instId": "BTC-USDT"}]}]
    return None


def _has_venue_keys(venue: str) -> bool:
    if venue == "alpaca_paper":
        return bool(
            os.environ.get("ALPACA_API_KEY", "").strip()
            and os.environ.get("ALPACA_API_SECRET", "").strip()
        )
    if venue == "binance_testnet":
        return bool(
            os.environ.get("BINANCE_API_KEY", "").strip()
            and os.environ.get("BINANCE_API_SECRET", "").strip()
        )
    if venue == "bybit_testnet":
        return bool(
            os.environ.get("BYBIT_API_KEY", "").strip()
            and os.environ.get("BYBIT_API_SECRET", "").strip()
        )
    if venue == "okx_demo":
        return bool(
            os.environ.get("OKX_API_KEY", "").strip()
            and os.environ.get("OKX_API_SECRET", "").strip()
            and os.environ.get("OKX_API_PASSPHRASE", "").strip()
        )
    return False


async def probe_public_rest(venue: str, *, timeout: float = 8.0) -> ProbeResult:
    norm_venue = normalize_target(venue)
    url, headers = _public_rest_url_and_headers(norm_venue)
    t0 = time.perf_counter()
    try:
        async with create_guarded_http_client(norm_venue, timeout=timeout) as client:
            resp = await client.get(url, headers=headers)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            if 200 <= resp.status_code < 300 and "restricted location" not in resp.text.lower():
                return ProbeResult(venue=norm_venue, probe="rest_public", ok=True, ms=elapsed_ms)
            err = classify_http_failure(resp.status_code, resp.text)
            return ProbeResult(
                venue=norm_venue,
                probe="rest_public",
                ok=False,
                ms=elapsed_ms,
                error=err.value,
            )
    except PaperGateViolationError:
        raise
    except (httpx.HTTPError, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err = classify_exception(exc, stage="rest")
        return ProbeResult(
            venue=norm_venue,
            probe="rest_public",
            ok=False,
            ms=elapsed_ms,
            error=err.value,
        )


async def probe_public_ws(venue: str, *, timeout: float = 8.0) -> ProbeResult | None:
    norm_venue = normalize_target(venue)
    target = _public_ws_target(norm_venue)
    if target is None:
        return None
    ws_url, sub_frames = target
    t0 = time.perf_counter()
    connected = False
    try:
        async with guarded_ws_connect(ws_url, norm_venue, open_timeout=timeout) as ws:
            connected = True
            for frame in sub_frames:
                await asyncio.wait_for(ws.send(json.dumps(frame)), timeout=timeout)
            msg = await asyncio.wait_for(ws.recv(), timeout=timeout)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            if msg:
                return ProbeResult(venue=norm_venue, probe="ws_public", ok=True, ms=elapsed_ms)
            return ProbeResult(
                venue=norm_venue,
                probe="ws_public",
                ok=False,
                ms=elapsed_ms,
                error=ErrorCategory.NO_FRAME.value,
            )
    except PaperGateViolationError:
        raise
    except (WebSocketException, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err = classify_exception(exc, stage="ws_recv" if connected else "ws_connect")
        return ProbeResult(
            venue=norm_venue,
            probe="ws_public",
            ok=False,
            ms=elapsed_ms,
            error=err.value,
        )


async def probe_signed_rest(venue: str, *, timeout: float = 8.0) -> ProbeResult:
    norm_venue = normalize_target(venue)
    t0 = time.perf_counter()
    try:
        async with create_guarded_http_client(
            norm_venue,
            require_okx_simulated_env=(norm_venue == "okx_demo"),
            timeout=timeout,
        ) as client:
            if norm_venue == "alpaca_paper":
                base = os.environ.get(
                    "ALPACA_TRADE_API_URL", "https://paper-api.alpaca.markets"
                ).rstrip("/")
                headers = {
                    "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"].strip(),
                    "APCA-API-SECRET-KEY": os.environ["ALPACA_API_SECRET"].strip(),
                }
                resp = await client.get(f"{base}/v2/account", headers=headers)
            elif norm_venue == "binance_testnet":
                base = os.environ.get(
                    "BINANCE_REST_URL", "https://testnet.binance.vision/api"
                ).rstrip("/")
                ts = str(int(time.time() * 1000))
                query = urlencode({"timestamp": ts, "recvWindow": "5000"})
                sig = hmac.new(
                    os.environ["BINANCE_API_SECRET"].strip().encode("utf-8"),
                    query.encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                resp = await client.get(
                    f"{base}/v3/account?{query}&signature={sig}",
                    headers={"X-MBX-APIKEY": os.environ["BINANCE_API_KEY"].strip()},
                )
            elif norm_venue == "bybit_testnet":
                base = os.environ.get(
                    "BYBIT_REST_URL", "https://api-testnet.bybit.com"
                ).rstrip("/")
                ts = str(int(time.time() * 1000))
                recv_window = "5000"
                api_key = os.environ["BYBIT_API_KEY"].strip()
                query = "accountType=UNIFIED"
                prehash = f"{ts}{api_key}{recv_window}{query}"
                sig = hmac.new(
                    os.environ["BYBIT_API_SECRET"].strip().encode("utf-8"),
                    prehash.encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                resp = await client.get(
                    f"{base}/v5/account/wallet-balance?{query}",
                    headers={
                        "X-BAPI-API-KEY": api_key,
                        "X-BAPI-TIMESTAMP": ts,
                        "X-BAPI-RECV-WINDOW": recv_window,
                        "X-BAPI-SIGN": sig,
                    },
                )
            elif norm_venue == "okx_demo":
                base = os.environ.get("OKX_REST_URL", "https://openapi.okx.com").rstrip("/")
                ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
                path = "/api/v5/account/balance"
                prehash = f"{ts}GET{path}"
                mac = hmac.new(
                    os.environ["OKX_API_SECRET"].strip().encode("utf-8"),
                    prehash.encode("utf-8"),
                    hashlib.sha256,
                ).digest()
                sig = base64.b64encode(mac).decode("ascii")
                resp = await client.get(
                    f"{base}{path}",
                    headers={
                        "OK-ACCESS-KEY": os.environ["OKX_API_KEY"].strip(),
                        "OK-ACCESS-SIGN": sig,
                        "OK-ACCESS-TIMESTAMP": ts,
                        "OK-ACCESS-PASSPHRASE": os.environ["OKX_API_PASSPHRASE"].strip(),
                    },
                )
            else:
                raise PaperGateViolationError(f"Signed REST unsupported for {norm_venue!r}")

            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            if 200 <= resp.status_code < 300 and "restricted location" not in resp.text.lower():
                if norm_venue == "bybit_testnet":
                    try:
                        ret_code = resp.json().get("retCode", 0)
                        if ret_code != 0:
                            return ProbeResult(
                                venue=norm_venue,
                                probe="rest_signed",
                                ok=False,
                                ms=elapsed_ms,
                                error=ErrorCategory.AUTH.value,
                            )
                    except (ValueError, TypeError) as exc:
                        logger.debug("conncheck_bybit_json_parse_skipped", error=str(exc))
                if norm_venue == "okx_demo":
                    try:
                        code = str(resp.json().get("code", "0"))
                        if code != "0":
                            return ProbeResult(
                                venue=norm_venue,
                                probe="rest_signed",
                                ok=False,
                                ms=elapsed_ms,
                                error=ErrorCategory.AUTH.value,
                            )
                    except (ValueError, TypeError) as exc:
                        logger.debug("conncheck_okx_json_parse_skipped", error=str(exc))
                return ProbeResult(venue=norm_venue, probe="rest_signed", ok=True, ms=elapsed_ms)
            err = classify_http_failure(resp.status_code, resp.text)
            return ProbeResult(
                venue=norm_venue,
                probe="rest_signed",
                ok=False,
                ms=elapsed_ms,
                error=err.value,
            )
    except PaperGateViolationError:
        raise
    except (httpx.HTTPError, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err = classify_exception(exc, stage="rest")
        return ProbeResult(
            venue=norm_venue,
            probe="rest_signed",
            ok=False,
            ms=elapsed_ms,
            error=err.value,
        )


async def probe_private_ws(venue: str, *, timeout: float = 8.0) -> ProbeResult:
    norm_venue = normalize_target(venue)
    t0 = time.perf_counter()
    connected = False
    try:
        auth_payload: dict[str, Any]
        if norm_venue == "alpaca_paper":
            ws_url = os.environ.get("ALPACA_TRADE_WSS_URL", "wss://paper-api.alpaca.markets/stream")
            auth_payload = {
                "action": "auth",
                "key": os.environ["ALPACA_API_KEY"].strip(),
                "secret": os.environ["ALPACA_API_SECRET"].strip(),
            }
        elif norm_venue == "binance_testnet":
            ws_url = os.environ.get(
                "BINANCE_WS_API_URL", "wss://ws-api.testnet.binance.vision/ws-api/v3"
            )
            ts = int(time.time() * 1000)
            query = urlencode({"apiKey": os.environ["BINANCE_API_KEY"].strip(), "timestamp": ts})
            sig = hmac.new(
                os.environ["BINANCE_API_SECRET"].strip().encode("utf-8"),
                query.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            auth_payload = {
                "id": "conncheck-1",
                "method": "account.status",
                "params": {
                    "apiKey": os.environ["BINANCE_API_KEY"].strip(),
                    "timestamp": ts,
                    "signature": sig,
                },
            }
        elif norm_venue == "bybit_testnet":
            ws_url = os.environ.get(
                "BYBIT_WS_PRIVATE_URL", "wss://stream-testnet.bybit.com/v5/private"
            )
            expires = int((time.time() + 10) * 1000)
            sig = hmac.new(
                os.environ["BYBIT_API_SECRET"].strip().encode("utf-8"),
                f"GET/realtime{expires}".encode(),
                hashlib.sha256,
            ).hexdigest()
            auth_payload = {
                "op": "auth",
                "args": [os.environ["BYBIT_API_KEY"].strip(), expires, sig],
            }
        elif norm_venue == "okx_demo":
            ws_url = os.environ.get("OKX_WS_PRIVATE_URL", "wss://wspap.okx.com:8443/ws/v5/private")
            ts_str = str(int(time.time()))
            prehash = f"{ts_str}GET/users/self/verify"
            mac = hmac.new(
                os.environ["OKX_API_SECRET"].strip().encode("utf-8"),
                prehash.encode("utf-8"),
                hashlib.sha256,
            ).digest()
            sig = base64.b64encode(mac).decode("ascii")
            auth_payload = {
                "op": "login",
                "args": [
                    {
                        "apiKey": os.environ["OKX_API_KEY"].strip(),
                        "passphrase": os.environ["OKX_API_PASSPHRASE"].strip(),
                        "timestamp": ts_str,
                        "sign": sig,
                    }
                ],
            }
        else:
            raise PaperGateViolationError(f"Private WS unsupported for {norm_venue!r}")

        async with guarded_ws_connect(
            ws_url,
            norm_venue,
            require_okx_simulated_env=(norm_venue == "okx_demo"),
            open_timeout=timeout,
        ) as ws:
            connected = True
            await asyncio.wait_for(ws.send(json.dumps(auth_payload)), timeout=timeout)
            msg = await asyncio.wait_for(ws.recv(), timeout=timeout)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            if not msg:
                return ProbeResult(
                    venue=norm_venue,
                    probe="ws_private",
                    ok=False,
                    ms=elapsed_ms,
                    error=ErrorCategory.NO_FRAME.value,
                )
            text = msg.decode("utf-8") if isinstance(msg, bytes) else str(msg)
            lower = text.lower()
            if '"success":false' in lower or '"code":"6000' in lower or '"status":401' in lower:
                return ProbeResult(
                    venue=norm_venue,
                    probe="ws_private",
                    ok=False,
                    ms=elapsed_ms,
                    error=ErrorCategory.AUTH.value,
                )
            return ProbeResult(venue=norm_venue, probe="ws_private", ok=True, ms=elapsed_ms)
    except PaperGateViolationError:
        raise
    except (WebSocketException, OSError, TimeoutError, ValueError, RuntimeError) as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err = classify_exception(exc, stage="ws_recv" if connected else "ws_connect")
        return ProbeResult(
            venue=norm_venue,
            probe="ws_private",
            ok=False,
            ms=elapsed_ms,
            error=err.value,
        )


def _select_targets(venue: str) -> list[str]:
    if venue.strip().lower() == "all":
        return list(ALL_TARGETS)
    return [normalize_target(venue)]


async def run_public_probes(
    venue: str = "all",
    *,
    timeout: float = 8.0,
) -> list[ProbeResult]:
    """Run public REST and public WebSocket probes concurrently."""
    assert_paper_trading_mode()
    selected = _select_targets(venue)
    tasks: list[Any] = []
    for v in selected:
        tasks.append(probe_public_rest(v, timeout=timeout))
        if v != "coingecko":
            tasks.append(probe_public_ws(v, timeout=timeout))
    raw_results = await asyncio.gather(*tasks)
    return [r for r in raw_results if r is not None]


async def run_signed_probes(
    venue: str = "all",
    *,
    require_keys: bool = False,
    timeout: float = 8.0,
) -> list[ProbeResult]:
    """Run read-only signed REST and private WS probes (skipping when keys are absent)."""
    assert_paper_trading_mode()
    selected = _select_targets(venue)
    results: list[ProbeResult] = []
    tasks: list[Any] = []

    for v in selected:
        if v == "coingecko":
            continue
        if not _has_venue_keys(v):
            for probe_name in ("rest_signed", "ws_private"):
                results.append(
                    ProbeResult(
                        venue=v,
                        probe=probe_name,
                        ok=False,
                        ms=0,
                        error=ErrorCategory.AUTH.value if require_keys else ErrorCategory.SKIPPED.value,
                        skipped=not require_keys,
                    )
                )
            continue
        tasks.append(probe_signed_rest(v, timeout=timeout))
        tasks.append(probe_private_ws(v, timeout=timeout))

    if tasks:
        results.extend(await asyncio.gather(*tasks))
    return results


async def run_conncheck_suite(
    venue: str = "all",
    *,
    signed: bool = False,
    require_keys: bool = False,
    timeout: float = 8.0,
) -> list[ProbeResult]:
    """Run selected read-only venue probes concurrently."""
    assert_paper_trading_mode()
    results = await run_public_probes(venue, timeout=timeout)
    if signed:
        results.extend(
            await run_signed_probes(venue, require_keys=require_keys, timeout=timeout)
        )
    return results


def create_conncheck_router(
    auth_dependency: Any,
    allowed_venue: str | None = None,
    *,
    rate_limit_dependency: Any | None = None,
) -> APIRouter:
    """FastAPI router mounted at `/admin/conncheck` on ingest (`allowed_venue=None`)
    and on each executor (`allowed_venue=settings.executor_broker`).
    """
    router = APIRouter()
    deps = [Depends(auth_dependency), Depends(rate_limit_dependency or rate_limit_conncheck)]

    @router.get("/admin/conncheck", dependencies=deps)
    async def http_conncheck(
        venue: str = Query(default="all"),
        signed: bool = Query(default=False),
    ) -> dict[str, Any]:
        target_venue = allowed_venue or venue
        allow_signed = signed if allowed_venue is not None else False
        try:
            results = await run_conncheck_suite(target_venue, signed=allow_signed)
        except PaperGateViolationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        all_ok = all(r.ok or r.skipped for r in results)
        return {
            "ok": all_ok,
            "venue_scope": target_venue,
            "signed": allow_signed,
            "results": [r.to_dict() for r in results],
        }

    return router


def cli_main(argv: list[str] | None = None) -> int:
    if "PYTEST_CURRENT_TEST" not in os.environ:
        load_dotenv(override=False)
    parser = argparse.ArgumentParser(
        prog="conncheck",
        description="BaturTrade read-only venue connectivity tester",
    )
    parser.add_argument(
        "--venue",
        default="all",
        choices=["all", "alpaca_paper", "binance_testnet", "bybit_testnet", "okx_demo", "coingecko"],
    )
    parser.add_argument(
        "--signed",
        action="store_true",
        help="Run read-only signed REST + private WS probes",
    )
    parser.add_argument(
        "--require-keys",
        action="store_true",
        help="Fail if signed keys are missing",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--timeout", type=float, default=8.0, help="Per-probe timeout in seconds")
    args = parser.parse_args(argv)

    try:
        results = asyncio.run(
            run_conncheck_suite(
                args.venue,
                signed=args.signed,
                require_keys=args.require_keys,
                timeout=args.timeout,
            )
        )
    except PaperGateViolationError as exc:
        print(f"FATAL PAPER GATE: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    else:
        print(f"{'venue':<16} {'probe':<14} {'ok':<8} {'ms':<6} {'error'}")
        for r in results:
            status_str = "skipped" if r.skipped else ("yes" if r.ok else "no")
            print(f"{r.venue:<16} {r.probe:<14} {status_str:<8} {r.ms:<6} {r.error}")

    failed = any((not r.ok and not r.skipped) for r in results)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(cli_main())
