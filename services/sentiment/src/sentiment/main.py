"""FastAPI shell for services/sentiment (dark standby by default; lease:sentiment when active)."""

from __future__ import annotations

import asyncio
import os
import secrets
from collections import deque
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Annotated, Any

import structlog
from common.bus import create_redis_client
from common.contracts import SentimentScoreEvent
from common.db import create_db_pool
from common.leader import LeaderLease, resolve_lease_key
from common.log import configure_logging
from common.paper_gate import assert_paper_trading_mode
from fastapi import Depends, FastAPI, HTTPException, Query, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from sentiment.adapters.base import NewsAdapter
from sentiment.adapters.cryptopanic import CryptoPanicAdapter
from sentiment.adapters.reddit import RedditAdapter
from sentiment.adapters.rss import RssAdapter
from sentiment.adapters.twitter import TwitterAdapter
from sentiment.bus.publisher import SymbolCooldownTracker
from sentiment.llm.budget import CircuitBreaker, LlmBudgetGuard
from sentiment.llm.cache import HeadlineCache
from sentiment.llm.client import LlmClient
from sentiment.llm.verify import Tier2Verifier
from sentiment.models import ScoredDocument, VerificationRecord
from sentiment.nlp.cryptobert import create_scorer, run_startup_self_test
from sentiment.nlp.spike_gate import SpikeGate
from sentiment.persist.repo import SentimentRepo
from sentiment.settings import SentimentSettings, get_secret_value, get_settings
from sentiment.workers.ingest import DedupStore, PriorityDocQueue, run_ingest_worker
from sentiment.workers.publish import run_publish_worker
from sentiment.workers.score import run_score_worker
from sentiment.workers.verify import run_verify_worker

logger = structlog.get_logger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)


class BudgetStatusView(BaseModel):
    day_utc: str
    requests_this_run: int
    max_requests_per_run: int
    tokens_in: int
    tokens_out: int
    cost_usd: str
    daily_budget_usd: str
    daily_token_cap: int
    llm_circuit_breaker_open: bool


class RecentSentimentResponse(BaseModel):
    sentiment_enabled: bool
    leader: bool
    bert_backend: str
    expand_quote_family: bool
    budget: BudgetStatusView
    recent_events: list[SentimentScoreEvent]


class AppState:
    """Mutable runtime state attached to `app.state.ctx`."""

    def __init__(self, settings: SentimentSettings) -> None:
        self.settings = settings
        self.ready: bool = False
        self.lease: LeaderLease | None = None
        self.recent_events: deque[SentimentScoreEvent] = deque(maxlen=100)
        self.budget: LlmBudgetGuard = LlmBudgetGuard(
            max_requests_per_run=settings.max_llm_requests_per_run,
            daily_budget_usd=settings.sentiment_llm_daily_budget_usd,
            daily_token_cap=settings.sentiment_llm_daily_token_cap,
        )
        self.llm_breaker: CircuitBreaker = CircuitBreaker(
            failure_threshold=settings.sentiment_llm_breaker_failures,
            reset_sec=float(settings.sentiment_llm_breaker_reset_sec),
        )
        self.repo: SentimentRepo | None = None
        self._tasks: list[asyncio.Task[None]] = []


async def supervise_loop(
    name: str,
    lease: LeaderLease,
    coro_factory: Callable[[], Coroutine[Any, Any, None]],
    stop_event: asyncio.Event,
) -> None:
    """Run a background worker only while `lease:sentiment` is held; isolate crashes."""
    backoff = 1.0
    while not stop_event.is_set():
        if not lease.is_leader:
            await asyncio.sleep(0.5)
            continue
        try:
            await coro_factory()
            backoff = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("supervised_task_failed", worker=name, backoff_s=backoff, error=str(exc))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2.0, 30.0)


def _build_adapters(settings: SentimentSettings) -> list[NewsAdapter]:
    adapters: list[NewsAdapter] = []
    if settings.sentiment_rss_enabled:
        adapters.append(RssAdapter())
    if settings.sentiment_cryptopanic_enabled:
        adapters.append(
            CryptoPanicAdapter(
                api_key=get_secret_value(settings.cryptopanic_api_key),
                base_url=settings.sentiment_cryptopanic_base_url,
                enabled=True,
            )
        )
    if settings.sentiment_reddit_enabled:
        adapters.append(
            RedditAdapter(
                enabled=True,
                user_agent=settings.reddit_user_agent,
            )
        )
    if settings.sentiment_twitter_enabled:
        adapters.append(
            TwitterAdapter(
                enabled=True,
                bearer_token=get_secret_value(settings.twitter_bearer_token),
                min_followers=settings.sentiment_twitter_min_followers,
            )
        )
    return adapters


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.service_name, settings.log_level)
    state = AppState(settings)
    app.state.ctx = state

    # Dark standby mode (Phases 1-4 default): load nothing, poll nothing, acquire no lease.
    if not settings.sentiment_enabled:
        logger.info("sentiment_dark_standby", sentiment_enabled=False)
        state.ready = True
        yield
        state.ready = False
        return

    # Active mode (Phase 5): fail closed unless TRADING_MODE=paper.
    assert_paper_trading_mode(settings.trading_mode)

    scorer = create_scorer(settings, lazy_load=False)
    if settings.sentiment_bert_backend == "onnx_int8":
        await run_startup_self_test(scorer)

    redis = create_redis_client(settings.redis_url)
    db_pool = await create_db_pool(settings.database_url, min_size=1, max_size=4)
    repo = SentimentRepo(db_pool)
    state.repo = repo

    lease = LeaderLease(
        redis=redis,
        lease_key=resolve_lease_key(settings.service_name),
        ttl_ms=settings.leader_lease_ttl_ms,
    )
    state.lease = lease
    stop_event = asyncio.Event()

    adapters = _build_adapters(settings)
    dedup = DedupStore(redis=redis)
    ingest_queue = PriorityDocQueue(maxsize=settings.sentiment_bert_queue_max)
    verify_queue: asyncio.Queue[ScoredDocument] = asyncio.Queue(
        maxsize=settings.sentiment_bert_queue_max
    )
    publish_queue: asyncio.Queue[tuple[ScoredDocument, VerificationRecord]] = asyncio.Queue(
        maxsize=settings.sentiment_bert_queue_max
    )

    spike_gate = SpikeGate(
        min_abs_polarity=settings.sentiment_min_abs_polarity,
        llm_polarity_threshold=settings.sentiment_llm_polarity_threshold,
        volume_window_sec=settings.sentiment_volume_window_sec,
        volume_spike_n=settings.sentiment_volume_spike_n,
        always_verify_sources=settings.always_verify_source_set,
    )
    bert_breaker = CircuitBreaker(failure_threshold=5, reset_sec=60.0)
    llm_client = LlmClient(settings)
    cache = HeadlineCache(ttl_sec=settings.sentiment_llm_cache_ttl_sec, redis=redis)
    verifier = Tier2Verifier(
        client=llm_client,
        budget=state.budget,
        breaker=state.llm_breaker,
        cache=cache,
        stale_news_sec=settings.sentiment_stale_news_sec,
    )
    cooldown = SymbolCooldownTracker(cooldown_sec=settings.sentiment_symbol_cooldown_sec)

    lease_task = asyncio.create_task(lease.run(stop_event), name="sentiment-lease")
    state._tasks = [
        lease_task,
        asyncio.create_task(
            supervise_loop(
                "ingest",
                lease,
                lambda: run_ingest_worker(
                    adapters=adapters,
                    dedup=dedup,
                    queue=ingest_queue,
                    lease=lease,
                    stop_event=stop_event,
                    poll_interval_sec=settings.sentiment_rss_poll_interval_sec,
                ),
                stop_event,
            ),
            name="sentiment-ingest",
        ),
        asyncio.create_task(
            supervise_loop(
                "score",
                lease,
                lambda: run_score_worker(
                    ingest_queue=ingest_queue,
                    verify_queue=verify_queue,
                    scorer=scorer,
                    spike_gate=spike_gate,
                    lease=lease,
                    stop_event=stop_event,
                    expand_quote_family=settings.sentiment_expand_quote_family,
                    bert_breaker=bert_breaker,
                ),
                stop_event,
            ),
            name="sentiment-score",
        ),
        asyncio.create_task(
            supervise_loop(
                "verify",
                lease,
                lambda: run_verify_worker(
                    verify_queue=verify_queue,
                    publish_queue=publish_queue,
                    verifier=verifier,
                    lease=lease,
                    stop_event=stop_event,
                ),
                stop_event,
            ),
            name="sentiment-verify",
        ),
        asyncio.create_task(
            supervise_loop(
                "publish",
                lease,
                lambda: run_publish_worker(
                    publish_queue=publish_queue,
                    repo=repo,
                    redis=redis,
                    lease=lease,
                    cooldown=cooldown,
                    stop_event=stop_event,
                    app_state=state,
                ),
                stop_event,
            ),
            name="sentiment-publish",
        ),
    ]

    state.ready = True
    logger.info(
        "sentiment_active",
        backend=settings.sentiment_bert_backend,
        lease_key=lease.lease_key,
    )

    try:
        yield
    finally:
        state.ready = False
        stop_event.set()
        for task in state._tasks:
            task.cancel()
        if state._tasks:
            await asyncio.gather(*state._tasks, return_exceptions=True)
        await lease.release(handover=True)
        await llm_client.aclose()
        if hasattr(scorer, "aclose"):
            await scorer.aclose()
        for adapter in adapters:
            if hasattr(adapter, "aclose"):
                await adapter.aclose()
        await db_pool.close()
        await redis.aclose()


def _get_ctx(app: FastAPI) -> AppState:
    ctx: AppState | None = getattr(app.state, "ctx", None)
    if ctx is None:
        ctx = AppState(get_settings())
        app.state.ctx = ctx
    return ctx


def create_app() -> FastAPI:
    """Create and configure the FastAPI sentiment service application."""
    settings = get_settings()
    docs_url = "/docs" if settings.sentiment_docs_enabled else None
    openapi_url = "/openapi.json" if settings.sentiment_docs_enabled else None
    application = FastAPI(
        title="BaturTrade Sentiment Service",
        lifespan=lifespan,
        docs_url=docs_url,
        redoc_url=None,
        openapi_url=openapi_url,
    )
    application.state.ctx = AppState(settings)

    def verify_admin_token(
        creds: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)],
    ) -> None:
        ctx = _get_ctx(application)
        expected = get_secret_value(ctx.settings.ops_control_token) or os.environ.get(
            "OPS_CONTROL_TOKEN", ""
        ).strip()
        if (
            creds is None
            or creds.scheme.lower() != "bearer"
            or not expected
            or not secrets.compare_digest(creds.credentials, expected)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="unauthorized",
            )

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/readyz")
    async def readyz() -> dict[str, bool]:
        ctx = _get_ctx(application)
        is_leader = bool(ctx.lease and ctx.lease.is_leader)
        return {
            "ready": ctx.ready,
            "sentiment_enabled": ctx.settings.sentiment_enabled,
            "leader": is_leader,
        }

    @application.get(
        "/admin/recent",
        response_model=RecentSentimentResponse,
        dependencies=[Depends(verify_admin_token)],
    )
    async def admin_recent(
        limit: int = Query(default=20, ge=1, le=100),
    ) -> RecentSentimentResponse:
        ctx = _get_ctx(application)
        events = list(ctx.recent_events)[:limit]
        if not events and ctx.repo is not None:
            events = await ctx.repo.fetch_recent_scores(limit=limit)
        return RecentSentimentResponse(
            sentiment_enabled=ctx.settings.sentiment_enabled,
            leader=bool(ctx.lease and ctx.lease.is_leader),
            bert_backend=ctx.settings.sentiment_bert_backend,
            expand_quote_family=ctx.settings.sentiment_expand_quote_family,
            budget=BudgetStatusView(
                day_utc=ctx.budget.day_utc.isoformat(),
                requests_this_run=ctx.budget.requests_this_run,
                max_requests_per_run=ctx.budget.max_requests_per_run,
                tokens_in=ctx.budget.tokens_in_today,
                tokens_out=ctx.budget.tokens_out_today,
                cost_usd=str(ctx.budget.cost_usd_today),
                daily_budget_usd=str(ctx.settings.sentiment_llm_daily_budget_usd),
                daily_token_cap=ctx.settings.sentiment_llm_daily_token_cap,
                llm_circuit_breaker_open=ctx.llm_breaker.is_open,
            ),
            recent_events=events,
        )

    return application


app = create_app()
