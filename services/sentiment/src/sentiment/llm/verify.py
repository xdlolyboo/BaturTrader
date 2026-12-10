"""Tier 2 verification orchestrator: cache -> breaker -> budget -> LLM -> fail-closed validation."""

from __future__ import annotations

import json

import httpx
import structlog

from sentiment.llm.budget import CircuitBreaker, LlmBudgetGuard
from sentiment.llm.cache import HeadlineCache
from sentiment.llm.client import LlmClient
from sentiment.llm.schema import parse_llm_json, validate_against_context
from sentiment.models import ScoredDocument, VerificationRecord
from sentiment.nlp.normalize import is_stale_news

logger = structlog.get_logger(__name__)


class Tier2Verifier:
    """Fail-closed Tier 2 LLM verifier with cache, budget, and circuit breaker."""

    def __init__(
        self,
        *,
        client: LlmClient,
        budget: LlmBudgetGuard,
        breaker: CircuitBreaker,
        cache: HeadlineCache,
        stale_news_sec: int = 21600,
    ) -> None:
        self.client = client
        self.budget = budget
        self.breaker = breaker
        self.cache = cache
        self.stale_news_sec = stale_news_sec

    async def verify(self, scored: ScoredDocument) -> VerificationRecord:
        doc = scored.document
        is_stale = doc.quality_flag == "stale" or is_stale_news(
            doc.published_at, stale_sec=self.stale_news_sec
        )

        # 1. Exact headline cache check (free, does not consume per-run budget)
        cached = await self.cache.get(doc.headline)
        if cached is not None:
            try:
                checked = validate_against_context(
                    cached,
                    cryptobert_polarity=scored.bert_score.polarity,
                    is_stale=is_stale,
                )
                return VerificationRecord(
                    status="cache_hit",
                    provider="cache",
                    model_name="headline_cache",
                    output=checked,
                )
            except ValueError:
                pass  # Re-verify if cached output fails context check

        # 2. Circuit breaker check
        if self.breaker.is_open:
            return VerificationRecord(
                status="circuit_open",
                provider=self.client.settings.sentiment_llm_provider,
                model_name="",
                error_detail="llm_circuit_breaker_open",
            )

        # 3. Pre-flight budget check
        allowed, reason = self.budget.can_call()
        if not allowed:
            return VerificationRecord(
                status="budget",
                provider=self.client.settings.sentiment_llm_provider,
                model_name="",
                error_detail=reason,
            )

        # 4. Call LLM with up to 1 retry on invalid JSON/schema
        for attempt in range(2):
            try:
                raw = await self.client.verify_document(
                    doc,
                    scored.bert_score,
                    scored.target_symbols,
                    budget=self.budget,
                )
            except PermissionError as exc:
                return VerificationRecord(
                    status="budget",
                    provider=self.client.settings.sentiment_llm_provider,
                    model_name="",
                    error_detail=str(exc),
                )
            except (httpx.HTTPError, RuntimeError, KeyError, IndexError, ValueError) as exc:
                self.breaker.record_failure()
                logger.warning("tier2_llm_call_error", attempt=attempt + 1, error=str(exc))
                return VerificationRecord(
                    status="error",
                    provider=self.client.settings.sentiment_llm_provider,
                    model_name="",
                    error_detail=str(exc),
                )

            try:
                parsed = parse_llm_json(raw.content)
                checked = validate_against_context(
                    parsed,
                    cryptobert_polarity=scored.bert_score.polarity,
                    is_stale=is_stale,
                )
                self.breaker.record_success()
                await self.cache.set(doc.headline, checked)
                return VerificationRecord(
                    status="ok",
                    provider=raw.provider,
                    model_name=raw.model,
                    output=checked,
                    prompt_tokens=raw.prompt_tokens,
                    completion_tokens=raw.completion_tokens,
                    cost_usd=raw.cost_usd,
                    raw_response=raw.raw_payload,
                )
            except (json.JSONDecodeError, ValueError) as exc:
                self.breaker.record_failure()
                logger.warning(
                    "tier2_llm_schema_invalid",
                    attempt=attempt + 1,
                    provider=raw.provider,
                    model=raw.model,
                    error=str(exc),
                )
                if attempt == 0 and self.budget.can_call()[0] and not self.breaker.is_open:
                    continue
                return VerificationRecord(
                    status="invalid",
                    provider=raw.provider,
                    model_name=raw.model,
                    prompt_tokens=raw.prompt_tokens,
                    completion_tokens=raw.completion_tokens,
                    cost_usd=raw.cost_usd,
                    raw_response=raw.raw_payload,
                    error_detail=str(exc),
                )

        return VerificationRecord(
            status="error",
            provider=self.client.settings.sentiment_llm_provider,
            model_name="",
            error_detail="unreachable",
        )
