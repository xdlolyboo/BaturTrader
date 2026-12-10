"""Per-run request cap, daily USD/token budget guard, and circuit breaker."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal

# Fallback per-1K token USD estimates when provider omits explicit usage cost
_DEFAULT_IN_USD_PER_1K = Decimal("0.00015")
_DEFAULT_OUT_USD_PER_1K = Decimal("0.00060")


def estimate_cost_usd(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    model: str = "",
) -> Decimal:
    """Estimate USD cost for an LLM call; free OpenRouter models return 0."""
    if ":free" in model or model == "openrouter/free":
        return Decimal(0)
    in_cost = (Decimal(max(0, prompt_tokens)) / Decimal(1000)) * _DEFAULT_IN_USD_PER_1K
    out_cost = (Decimal(max(0, completion_tokens)) / Decimal(1000)) * _DEFAULT_OUT_USD_PER_1K
    return (in_cost + out_cost).quantize(Decimal("0.000001"))


class LlmBudgetGuard:
    """Enforces MAX_LLM_REQUESTS_PER_RUN plus daily USD and token caps."""

    def __init__(
        self,
        *,
        max_requests_per_run: int = 40,
        daily_budget_usd: Decimal = Decimal("5.00"),
        daily_token_cap: int = 500_000,
        date_provider: Callable[[], date] | None = None,
    ) -> None:
        self.max_requests_per_run = max_requests_per_run
        self.daily_budget_usd = daily_budget_usd
        self.daily_token_cap = daily_token_cap
        self._date_provider = date_provider or (lambda: datetime.now(UTC).date())

        self.day_utc: date = self._date_provider()
        self.requests_this_run: int = 0
        self.tokens_in_today: int = 0
        self.tokens_out_today: int = 0
        self.cost_usd_today: Decimal = Decimal(0)
        self.calls_today: int = 0

    def _roll_day_if_needed(self) -> None:
        today = self._date_provider()
        if today != self.day_utc:
            self.day_utc = today
            self.tokens_in_today = 0
            self.tokens_out_today = 0
            self.cost_usd_today = Decimal(0)
            self.calls_today = 0

    def can_call(self) -> tuple[bool, str]:
        """Check whether another uncached LLM HTTP request is permitted."""
        self._roll_day_if_needed()
        if self.requests_this_run >= self.max_requests_per_run:
            return (False, "run_cap")
        if self.cost_usd_today >= self.daily_budget_usd:
            return (False, "daily_usd_cap")
        if (self.tokens_in_today + self.tokens_out_today) >= self.daily_token_cap:
            return (False, "daily_token_cap")
        return (True, "ok")

    def reserve_request(self) -> tuple[bool, str]:
        """Atomically check budget and increment the per-run request counter."""
        allowed, reason = self.can_call()
        if not allowed:
            return (False, reason)
        self.requests_this_run += 1
        self.calls_today += 1
        return (True, "ok")

    def record_usage(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: Decimal | None = None,
        *,
        model: str = "",
    ) -> Decimal:
        """Record token and USD usage after a completed provider call."""
        self._roll_day_if_needed()
        self.tokens_in_today += max(0, prompt_tokens)
        self.tokens_out_today += max(0, completion_tokens)
        resolved_cost = (
            cost_usd
            if cost_usd is not None
            else estimate_cost_usd(prompt_tokens, completion_tokens, model=model)
        )
        self.cost_usd_today += resolved_cost
        return resolved_cost


class CircuitBreaker:
    """Consecutive-failure circuit breaker with timed half-open recovery."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        reset_sec: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.reset_sec = reset_sec
        self._clock = clock or time.monotonic
        self._consecutive_failures: int = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        # Half-open probe allowed once reset_sec has elapsed
        return (self._clock() - self._opened_at) < self.reset_sec

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.failure_threshold:
            self._opened_at = self._clock()
