"""Pre-trade risk evaluator chain, daily-loss circuit breaker, and kill-switch isolation."""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from executor.adapters.base import ExtendedBrokerAdapter
from executor.adapters.rules import quantize_and_validate
from executor.config import ExecutorSettings
from executor.domain import (
    OrderRequest,
    OrderType,
    RiskRejectedError,
    Side,
    TimeInForce,
    Venue,
)
from executor.persist import PriceRepository

log = structlog.get_logger(__name__)

GLOBAL_KILL_KEY = "risk:kill_switch"
PAUSED_KEY = "ops:engine:paused"
_CANONICAL_SYMBOL_RE = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+$")


def venue_kill_key(venue: Venue) -> str:
    return f"risk:kill_switch:{venue.value}"


class KillSwitchManager:
    """Manages global (`risk:kill_switch`) and per-venue (`risk:kill_switch:{venue}`) Redis keys."""

    def __init__(self, redis: Redis, *, venue: Venue) -> None:
        self.redis = redis
        self.venue = venue
        self.venue_key = venue_kill_key(venue)
        self.global_key = GLOBAL_KILL_KEY

    async def ping(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except (RedisError, OSError, TimeoutError):
            return False

    async def is_venue_armed(self) -> bool:
        return bool(await self.redis.get(self.venue_key))

    async def is_global_armed(self) -> bool:
        return bool(await self.redis.get(self.global_key))

    async def get_states(self) -> tuple[bool, bool]:
        """Return (venue_armed, global_armed) atomically via MGET."""
        vals = await self.redis.mget(self.venue_key, self.global_key)
        return bool(vals[0]), bool(vals[1])

    async def is_armed(self) -> bool:
        venue_armed, global_armed = await self.get_states()
        return venue_armed or global_armed

    async def arm_venue(self, *, reason: str = "", requested_by: str = "") -> None:
        await self.redis.set(self.venue_key, "1")
        log.warning(
            "kill_switch_venue_armed",
            venue=self.venue.value,
            key=self.venue_key,
            reason=reason,
            requested_by=requested_by,
        )

    async def arm_global(self, *, reason: str = "", requested_by: str = "") -> None:
        await self.redis.mset({self.venue_key: "1", self.global_key: "1"})
        log.critical(
            "kill_switch_global_armed",
            venue=self.venue.value,
            reason=reason,
            requested_by=requested_by,
        )

    async def reset_venue(self, *, reason: str = "", requested_by: str = "") -> None:
        await self.redis.delete(self.venue_key)
        log.info(
            "kill_switch_venue_reset",
            venue=self.venue.value,
            key=self.venue_key,
            reason=reason,
            requested_by=requested_by,
        )


class PauseManager:
    """Manages shared pause flag (`ops:engine:paused`) in Redis."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.key = PAUSED_KEY

    async def is_paused(self) -> bool:
        return bool(await self.redis.get(self.key))

    async def set_paused(self, paused: bool) -> None:
        if paused:
            await self.redis.set(self.key, "1")
        else:
            await self.redis.delete(self.key)


class PreTradeRiskEngine:
    """Fail-closed 13-step pre-trade risk evaluation chain scoped to a single venue."""

    def __init__(
        self,
        *,
        settings: ExecutorSettings,
        venue: Venue,
        adapter: ExtendedBrokerAdapter,
        price_repo: PriceRepository,
        order_store: Any,
        kill_switch: KillSwitchManager,
        pause_mgr: PauseManager,
        notify_pub: Any | None = None,
        reserved_notional_fn: Callable[[], Decimal] | None = None,
        open_order_count_fn: Callable[[], int] | None = None,
    ) -> None:
        self.settings = settings
        self.venue = venue
        self.adapter = adapter
        self.price_repo = price_repo
        self.order_store = order_store
        self.kill_switch = kill_switch
        self.pause_mgr = pause_mgr
        self.notify_pub = notify_pub
        self._reserved_notional_fn = reserved_notional_fn or (lambda: Decimal(0))
        self._open_order_count_fn = open_order_count_fn or (lambda: 0)
        self.broker_ready: bool = True

    def set_oms_hooks(
        self,
        *,
        reserved_notional_fn: Callable[[], Decimal],
        open_order_count_fn: Callable[[], int],
    ) -> None:
        self._reserved_notional_fn = reserved_notional_fn
        self._open_order_count_fn = open_order_count_fn

    async def evaluate(self, req: OrderRequest) -> None:
        # Step 1: Kill-switch check (Locked Option A: identical RISK_KILL_SWITCH for global & venue)
        if await self.kill_switch.is_armed():
            raise RiskRejectedError("RISK_KILL_SWITCH", f"Kill switch armed for {self.venue.value}")

        # Step 2: Pause check
        if await self.pause_mgr.is_paused():
            raise RiskRejectedError("RISK_PAUSED", "Trading paused by operator")

        # Step 3: Broker readiness check
        if not self.broker_ready:
            raise RiskRejectedError("RISK_BROKER_DOWN", f"Adapter {self.venue.value} unavailable")

        # Step 4: Venue match
        if req.venue != self.venue:
            raise RiskRejectedError(
                "RISK_VENUE_MISMATCH", f"Order venue={req.venue} != {self.venue}"
            )

        # Step 5: Schema validity
        if not _CANONICAL_SYMBOL_RE.match(req.symbol):
            raise RiskRejectedError("RISK_INVALID", f"Non-canonical symbol {req.symbol!r}")
        if not req.symbol.endswith(f"/{self.venue.quote_currency}"):
            raise RiskRejectedError(
                "RISK_INVALID",
                f"{self.venue.value} requires /{self.venue.quote_currency}, got {req.symbol}",
            )
        if not req.has_valid_qty_xor_notional():
            raise RiskRejectedError(
                "RISK_INVALID", "Exactly one of positive quantity or notional is required"
            )
        if req.order_type == OrderType.LIMIT and (
            req.limit_price is None or req.limit_price <= Decimal(0)
        ):
            raise RiskRejectedError("RISK_INVALID", "LIMIT order requires positive limit_price")

        # Step 7 (early check before quantization): Order type & TIF support
        if req.order_type not in {OrderType.MARKET, OrderType.LIMIT}:
            raise RiskRejectedError("RISK_UNSUPPORTED", f"Unsupported order_type {req.order_type}")
        if self.venue == Venue.ALPACA_PAPER and req.time_in_force == TimeInForce.FOK:
            raise RiskRejectedError("RISK_UNSUPPORTED", "Alpaca crypto does not support FOK")

        # Step 6: Asset rules & lot size / tick / min_notional
        rules = await self.adapter.get_asset_rules(req.symbol)
        # Validate direct notional/limit rules before fetching market candle when possible
        ref_for_rules = req.limit_price if req.limit_price is not None else Decimal(1)
        if req.order_type == OrderType.MARKET and req.quantity is not None:
            # Need real reference price for min_notional check on qty market orders
            last_price, _ = await self.price_repo.get_last_price(
                req.symbol,
                self.adapter.candle_source,
                max_age_ms=self.settings.executor_price_max_age_ms,
            )
            ref_for_rules = last_price
        else:
            last_price = None  # fetched below after notional pre-check

        q_qty, q_notional, q_price = quantize_and_validate(
            rules,
            req.order_type,
            req.quantity,
            req.notional,
            req.limit_price,
            ref_for_rules,
        )

        # Step 8: Max notional pre-check when limit_price or notional is already known
        notional_cap = self.settings.executor_max_notional_usd
        if self.venue == Venue.ALPACA_PAPER:
            notional_cap = min(notional_cap, Decimal(200000))
        if req.risk.max_notional is not None and req.risk.max_notional > Decimal(0):
            notional_cap = min(notional_cap, req.risk.max_notional)

        if q_notional is not None:
            pre_est_notional: Decimal | None = q_notional
        elif q_qty is not None and q_price is not None:
            pre_est_notional = q_qty * q_price
        else:
            pre_est_notional = None

        if pre_est_notional is not None and pre_est_notional > notional_cap:
            raise RiskRejectedError(
                "RISK_MAX_NOTIONAL",
                f"Estimated notional {pre_est_notional} > cap {notional_cap}",
            )

        # Step 9: Fat-finger check against this venue's 1Min candle close
        if last_price is None:
            last_price, _ = await self.price_repo.get_last_price(
                req.symbol,
                self.adapter.candle_source,
                max_age_ms=self.settings.executor_price_max_age_ms,
            )

        if req.order_type == OrderType.LIMIT and q_price is not None:
            bps = Decimal(self.settings.executor_fat_finger_bps) / Decimal(10000)
            if req.side == Side.BUY and q_price > last_price * (Decimal(1) + bps):
                raise RiskRejectedError(
                    "RISK_FAT_FINGER",
                    f"BUY limit {q_price} > {last_price} * (1 + {bps})",
                )
            if req.side == Side.SELL and q_price < last_price * (Decimal(1) - bps):
                raise RiskRejectedError(
                    "RISK_FAT_FINGER",
                    f"SELL limit {q_price} < {last_price} * (1 - {bps})",
                )

        # Finalize est_qty and est_notional using last_price
        if q_qty is not None:
            est_qty = q_qty
            est_notional = q_qty * (q_price if q_price is not None else last_price)
        else:
            assert q_notional is not None
            est_notional = q_notional
            est_qty = (
                (q_notional / last_price) if last_price > Decimal(0) else Decimal(0)
            )

        if est_notional > notional_cap:
            raise RiskRejectedError(
                "RISK_MAX_NOTIONAL",
                f"Estimated notional {est_notional} > cap {notional_cap}",
            )

        # Step 10: Daily loss circuit breaker (venue-only kill + cancel opens, NO flatten)
        account = await self.adapter.get_account()
        daily_pnl = account.realized_pnl_today + account.unrealized_pnl
        if daily_pnl <= -self.settings.executor_daily_max_loss_usd:
            await self.kill_switch.arm_venue(reason="RISK_DAILY_LOSS")
            try:
                await self.adapter.cancel_all_open_orders()
            except Exception:
                log.exception("daily_loss_cancel_all_failed", venue=self.venue.value)
            if self.notify_pub is not None:
                await self.notify_pub.publish_risk_breach(
                    venue=self.venue,
                    reason="RISK_DAILY_LOSS",
                    detail=(
                        f"daily_pnl={daily_pnl} <= "
                        f"-{self.settings.executor_daily_max_loss_usd}"
                    ),
                    client_order_id=req.client_order_id,
                    symbol=req.symbol,
                    critical=True,
                )
            raise RiskRejectedError(
                "RISK_DAILY_LOSS",
                f"Daily PnL {daily_pnl} breached -{self.settings.executor_daily_max_loss_usd}",
            )

        # Step 11: Spot no-short check
        if req.side == Side.SELL:
            positions = await self.adapter.get_positions()
            pos_qty = sum(
                (p.qty for p in positions if p.symbol == req.symbol),
                Decimal(0),
            )
            if est_qty > pos_qty:
                raise RiskRejectedError(
                    "RISK_NO_SHORT",
                    f"SELL qty {est_qty} > held position {pos_qty} for {req.symbol}",
                )

        # Step 12: Buying power & open-order cap check
        if not req.risk.reduce_only:
            if self._open_order_count_fn() >= self.settings.executor_max_open_orders:
                raise RiskRejectedError(
                    "RISK_MAX_OPEN_ORDERS",
                    f"Open orders >= {self.settings.executor_max_open_orders}",
                )
            if req.side == Side.BUY:
                reserved = self._reserved_notional_fn()
                available_bp = account.buying_power - reserved
                if est_notional > available_bp:
                    raise RiskRejectedError(
                        "RISK_BUYING_POWER",
                        f"Required {est_notional} > available buying_power {available_bp}",
                    )

        # Step 13: Per-order RiskParameters tightening override
        if (
            req.risk.max_deviation_bps is not None
            and req.risk.max_deviation_bps > 0
            and req.order_type == OrderType.LIMIT
            and q_price is not None
        ):
            override_bps = Decimal(req.risk.max_deviation_bps) / Decimal(10000)
            if req.side == Side.BUY and q_price > last_price * (Decimal(1) + override_bps):
                raise RiskRejectedError(
                    "RISK_OVERRIDE",
                    f"BUY limit {q_price} exceeds per-order max_deviation_bps={req.risk.max_deviation_bps}",
                )
            if req.side == Side.SELL and q_price < last_price * (Decimal(1) - override_bps):
                raise RiskRejectedError(
                    "RISK_OVERRIDE",
                    f"SELL limit {q_price} breaches per-order max_deviation_bps={req.risk.max_deviation_bps}",
                )
