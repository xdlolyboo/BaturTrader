"""Async HTTP Tier 2 LLM client: OpenRouter primary free fallback chain + OpenAI/Anthropic."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import structlog

from sentiment.adapters.base import create_sentiment_http_client
from sentiment.llm.budget import LlmBudgetGuard, estimate_cost_usd
from sentiment.models import BertScore, CanonicalDocument
from sentiment.settings import DEFAULT_PROMPTS_DIR, SentimentSettings, get_secret_value

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LlmRawResponse:
    """Raw provider response metadata before/alongside schema validation."""

    provider: str
    model: str
    content: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    raw_payload: dict[str, Any]


def load_prompts(prompts_dir: Path | None = None) -> tuple[str, str, list[dict[str, Any]]]:
    """Load system prompt, user template, and few-shot trap examples."""
    base = prompts_dir or DEFAULT_PROMPTS_DIR
    system_prompt = (base / "legitimacy_system.txt").read_text(encoding="utf-8").strip()
    user_template = (base / "legitimacy_user.txt").read_text(encoding="utf-8").strip()
    shots = json.loads((base / "legitimacy_shots.json").read_text(encoding="utf-8"))
    return system_prompt, user_template, list(shots)


def format_user_prompt(
    template: str,
    doc: CanonicalDocument,
    score: BertScore,
    target_symbols: tuple[str, ...],
) -> str:
    """Render the legitimacy_user.txt template for a scored document."""
    return template.format(
        source=doc.source,
        url=doc.url,
        published_at=doc.published_at.isoformat(),
        symbols=", ".join(target_symbols) if target_symbols else "UNKNOWN",
        headline=doc.headline[:500],
        body_excerpt=doc.body[:600],
        label=score.label,
        polarity=f"{score.polarity:.4f}",
        p_bear=f"{score.p_bearish:.4f}",
        p_neutral=f"{score.p_neutral:.4f}",
        p_bull=f"{score.p_bullish:.4f}",
    )


class LlmClient:
    """Sequential fallback LLM client over httpx (OpenRouter primary -> OpenAI/Anthropic)."""

    def __init__(
        self,
        settings: SentimentSettings,
        *,
        client: httpx.AsyncClient | None = None,
        prompts_dir: Path | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self.settings = settings
        self._owns_client = client is None
        self._client = client or create_sentiment_http_client(timeout=timeout_sec)
        self.system_prompt, self.user_template, self.shots = load_prompts(prompts_dir)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _build_messages(
        self,
        doc: CanonicalDocument,
        score: BertScore,
        target_symbols: tuple[str, ...],
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [{"role": "system", "content": self.system_prompt}]
        for shot in self.shots[:2]:
            inp = shot["input"]
            shot_user = self.user_template.format(**inp)
            messages.append({"role": "user", "content": shot_user})
            messages.append({"role": "assistant", "content": json.dumps(shot["output"])})
        messages.append(
            {
                "role": "user",
                "content": format_user_prompt(self.user_template, doc, score, target_symbols),
            }
        )
        return messages

    async def _call_openai_compatible(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
    ) -> LlmRawResponse:
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if provider == "openrouter":
            headers["HTTP-Referer"] = "https://baturtrade.local"
            headers["X-Title"] = "BaturTrade Sentiment"

        body: dict[str, Any] = {
            "model": model,
            "temperature": 0,
            "max_tokens": 400,
            "messages": messages,
            "response_format": {"type": "json_object"},
        }
        resp = await self._client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
        content = str(data["choices"][0]["message"]["content"])
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        raw_cost = usage.get("cost")
        cost_usd = (
            Decimal(str(raw_cost))
            if raw_cost is not None
            else estimate_cost_usd(prompt_tokens, completion_tokens, model=model)
        )
        return LlmRawResponse(
            provider=provider,
            model=model,
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            raw_payload=data,
        )

    async def _call_anthropic(
        self,
        *,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
    ) -> LlmRawResponse:
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        chat_msgs = [m for m in messages if m["role"] != "system"]
        body = {
            "model": model,
            "max_tokens": 400,
            "temperature": 0,
            "system": self.system_prompt,
            "messages": chat_msgs,
        }
        resp = await self._client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
        blocks = data.get("content") or []
        content = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict))
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("input_tokens") or 0)
        completion_tokens = int(usage.get("output_tokens") or 0)
        return LlmRawResponse(
            provider="anthropic",
            model=model,
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=estimate_cost_usd(prompt_tokens, completion_tokens, model=model),
            raw_payload=data,
        )

    def _provider_chain(self) -> list[tuple[str, str, str, str]]:
        """Return ordered (provider, base_url, api_key, model) attempts."""
        chain: list[tuple[str, str, str, str]] = []
        or_key = get_secret_value(self.settings.openrouter_api_key)
        oa_key = get_secret_value(self.settings.openai_api_key)
        an_key = get_secret_value(self.settings.anthropic_api_key)
        local_url = self.settings.sentiment_local_llm_base_url.strip()

        def _add_openrouter() -> None:
            if or_key:
                for model in self.settings.openrouter_model_list:
                    chain.append(
                        ("openrouter", self.settings.openrouter_base_url, or_key, model)
                    )

        def _add_openai() -> None:
            if oa_key:
                chain.append(
                    ("openai", "https://api.openai.com/v1", oa_key, self.settings.sentiment_llm_model)
                )

        def _add_anthropic() -> None:
            if an_key:
                chain.append(
                    ("anthropic", "https://api.anthropic.com", an_key, "claude-3-5-sonnet-latest")
                )

        def _add_local() -> None:
            if local_url:
                chain.append(("local", local_url, "", self.settings.sentiment_llm_model))

        primary = self.settings.sentiment_llm_provider
        if primary == "openrouter":
            _add_openrouter()
            _add_openai()
            _add_anthropic()
            _add_local()
        elif primary == "openai":
            _add_openai()
            _add_anthropic()
            _add_openrouter()
            _add_local()
        elif primary == "anthropic":
            _add_anthropic()
            _add_openai()
            _add_openrouter()
            _add_local()
        else:
            _add_local()
            _add_openrouter()
            _add_openai()
        return chain

    async def verify_document(
        self,
        doc: CanonicalDocument,
        score: BertScore,
        target_symbols: tuple[str, ...],
        *,
        budget: LlmBudgetGuard,
    ) -> LlmRawResponse:
        """Attempt Tier 2 completion along the ordered provider/model fallback chain."""
        chain = self._provider_chain()
        if not chain:
            raise RuntimeError("No Tier 2 LLM API keys or local endpoint configured")

        messages = self._build_messages(doc, score, target_symbols)
        last_exc: Exception | None = None

        for provider, base_url, api_key, model in chain:
            allowed, reason = budget.reserve_request()
            if not allowed:
                raise PermissionError(f"LLM budget exhausted: {reason}")
            try:
                if provider == "anthropic":
                    resp = await self._call_anthropic(
                        api_key=api_key,
                        model=model,
                        messages=messages,
                    )
                else:
                    resp = await self._call_openai_compatible(
                        provider=provider,
                        base_url=base_url,
                        api_key=api_key,
                        model=model,
                        messages=messages,
                    )
                budget.record_usage(
                    resp.prompt_tokens,
                    resp.completion_tokens,
                    resp.cost_usd,
                    model=resp.model,
                )
                return resp
            except PermissionError:
                raise
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                logger.warning(
                    "llm_provider_attempt_failed",
                    provider=provider,
                    model=model,
                    error=str(exc),
                )
                last_exc = exc
                continue

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("LLM fallback chain exhausted")
