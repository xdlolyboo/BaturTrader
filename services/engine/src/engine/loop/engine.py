"""Core async decision engine loop consuming `cg-decision` under `lease:engine`."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import redis.asyncio as redis
import structlog
from redis.exceptions import RedisError

from common.bus import (
    ack_envelopes,
    ensure_consumer_group,
    read_group_envelopes,
    xautoclaim_envelopes,
)
from common.contracts import (
    EmergencyCommandEvent,
    ExecutionReportEvent,
    MarketDataEvent,
    SentimentScoreEvent,
)
from common.leader import LeaderElector
from engine.bus.codec import (
    OrderPublisher,
    SignalPublisher,
    to_order_request,
    to_trade_signal,
)
from engine.bus.dedupe import BarDeduplicator
from engine.bus.ids import signal_id
from engine.config import EngineSettings
from engine.control.emergency import EmergencyController
from engine.domain.bar import CanonicalBar
from engine.domain.enums import SignalDirection, VenueId
from engine.domain.sentiment import SentimentScore
from engine.domain.signal import SignalEvent
from engine.fusion.pipeline import FusionPipeline, build_fusion_pipeline
from engine.loop.allocator import IntentAllocator
from engine.loop.lanes import VenueLane
from engine.loop.routing import (
    ORDERED_VENUES,
    VENUE_TO_SOURCE,
    in_universe,
    parse_source,
    source_to_venue,
    symbol_base,
)
from engine.notify.publisher import NotifyPublisher
from engine.ops.heartbeat import OpsHeartbeat
from engine.persistence.signals_repo import SignalRepository
from engine.risk.sizer import PositionSizer
from engine.state.intent_index import IntentIndex
from engine.state.sentiment_cache import SentimentTtlCache

log = structlog.get_logger(__name__)

MARKET_BARS_STREAM = "market.bars"
ORDERS_REPORTS_STREAM = "orders.reports"
SENTIMENT_SCORES_STREAM = "sentiment.scores"
CONTROL_EMERGENCY_STREAM = "control.emergency"

INBOUND_STREAMS: tuple[str, ...] = (
    CONTROL_EMERGENCY_STREAM,
    ORDERS_REPORTS_STREAM,
    SENTIMENT_SCORES_STREAM,
    MARKET_BARS_STREAM,
)


class EngineLoop:
    """Multi-venue decision engine with strict per-lane isolation and leader-guarded emission."""

    def __init__(
        self,
        settings: EngineSettings,
        redis_client: redis.Redis,
        db_pool: asyncpg.Pool,
        leader: LeaderElector,
        *,
        signals_repo: SignalRepository | None = None,
        orders_pub: OrderPublisher | None = None,
        signals_pub: SignalPublisher | None = None,
        notify_pub: NotifyPublisher | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self.settings = settings
        self._redis = redis_client
        self._db_pool = db_pool
        self._leader = leader
        self.leader = leader

        self._universe: dict[VenueId, frozenset[str]] = settings.universe_map()
        self.universe = self._universe

        self._lanes: dict[VenueId, VenueLane] = {
            venue: VenueLane.create(venue, settings.engine_strategy_module)
            for venue in ORDERED_VENUES
        }
        self.lanes = self._lanes

        self._dedupe = BarDeduplicator(redis_client)
        self.dedupe = self._dedupe

        self._sentiment = SentimentTtlCache(ttl_sec=settings.sentiment_ttl_sec)
        self.sentiment_cache = self._sentiment

        self._fusion: FusionPipeline = build_fusion_pipeline(settings)
        self.fusion = self._fusion

        self._allocator = IntentAllocator()
        self.allocator = self._allocator

        self._sizer = PositionSizer(
            base_notional=settings.engine_base_notional,
            max_notional=settings.engine_max_notional,
            min_notional=settings.engine_min_notional,
        )
        self.sizer = self._sizer

        self._intents = IntentIndex()
        self.intents = self._intents

        self.heartbeat = OpsHeartbeat(redis_client, leader=leader)
        self._notify = notify_pub or NotifyPublisher(redis_client)

        ctrl_kwargs: dict[str, Any] = {
            "redis_client": redis_client,
            "lanes": self._lanes,
            "ops_heartbeat": self.heartbeat,
            "notify_publisher": self._notify,
            "poll_interval_sec": settings.engine_kill_poll_interval_sec,
            "fail_closed_sec": settings.engine_redis_fail_closed_sec,
        }
        if clock is not None:
            ctrl_kwargs["clock"] = clock
        self._ctrl = EmergencyController(**ctrl_kwargs)
        self.ctrl = self._ctrl

        self._signals_repo = signals_repo or SignalRepository(db_pool)
        self._signals_pub = signals_pub or SignalPublisher(redis_client)
        self._orders_pub = orders_pub or OrderPublisher(redis_client)
        self.metrics: dict[str, int] = defaultdict(int)

    async def ensure_consumer_groups(self) -> None:
        """Idempotently create `cg-decision` on all four inbound Redis Streams."""
        for stream in INBOUND_STREAMS:
            await ensure_consumer_group(
                self._redis,
                stream=stream,
                group=self._settings.consumer_group,
                start_id="0",
            )

    async def restore_all_lanes_from_db(self, _fencing_token: int | None = None) -> None:
        """Restore all four VenueLane PortfolioViews, warm up indicators, and poll kill keys."""
        for venue in ORDERED_VENUES:
            await self._lanes[venue].portfolio.restore_from_db(self._db_pool, venue.value)
        await self.warmup_lanes_from_db()
        await self._ctrl.poll_kill_keys_once()

    async def warmup_lanes_from_db(self, max_bars: int = 60) -> int:
        """Warm up empty venue/symbol strategy states from recent Postgres `market_candles`.

        Steps strategies silently (no signal writes or order emissions) so cold starts and
        scheduled wake-up sessions can evaluate live bars immediately rather than waiting
        20-30 minutes for indicator warmup.
        """
        total_loaded = 0
        warmed_summary: dict[str, dict[str, int]] = {}
        try:
            async with self._db_pool.acquire() as conn:
                for venue in ORDERED_VENUES:
                    lane = self._lanes[venue]
                    source = VENUE_TO_SOURCE[venue].value
                    symbols = sorted(self._universe.get(venue, frozenset()))
                    for symbol in symbols:
                        if lane.buffer.count(venue, symbol) > 0:
                            continue
                        rows = await conn.fetch(
                            """
                            SELECT ts, symbol, timeframe, open, high, low, close, volume,
                                   vwap, exchange, source, event_id
                            FROM market_candles
                            WHERE source = $1
                              AND symbol = $2
                              AND timeframe = $3
                            ORDER BY ts DESC
                            LIMIT $4
                            """,
                            source,
                            symbol,
                            self._settings.bar_timeframe,
                            max_bars,
                        )
                        if not rows:
                            continue
                        for row in reversed(rows):
                            ts_val = row["ts"]
                            if isinstance(ts_val, datetime):
                                if ts_val.tzinfo is None:
                                    ts_val = ts_val.replace(tzinfo=UTC)
                                ts_ms = int(ts_val.timestamp() * 1000)
                            else:
                                ts_ms = int(ts_val)
                            close_dec = Decimal(str(row["close"]))
                            bar = CanonicalBar(
                                event_id=str(row["event_id"] or f"warmup:{source}:{symbol}:{ts_ms}"),
                                symbol=str(row["symbol"]),
                                timestamp=ts_ms,
                                timeframe=str(row["timeframe"]),
                                open=float(row["open"]),
                                high=float(row["high"]),
                                low=float(row["low"]),
                                close=float(close_dec),
                                close_dec=close_dec,
                                volume=float(row["volume"]),
                                source=source,
                                vwap=(
                                    float(row["vwap"])
                                    if row["vwap"] is not None and float(row["vwap"]) > 0.0
                                    else None
                                ),
                                exchange=str(row["exchange"]) if row["exchange"] else None,
                            )
                            accept_status = lane.buffer.accept(
                                venue, bar, self._settings.bar_interval_ms
                            )
                            if accept_status == "DUPLICATE_OR_OOO":
                                continue
                            if accept_status == "GAP_RESET":
                                for strategy in lane.strategies:
                                    strategy.reset_symbol(bar.symbol)
                            for strategy in lane.strategies:
                                strategy.on_bar(bar)
                            lane.last_bar_ms = bar.timestamp
                            total_loaded += 1
                        warmed_summary.setdefault(venue.value, {})[symbol] = lane.buffer.count(
                            venue, symbol
                        )
        except (asyncpg.PostgresError, OSError, TimeoutError, ValueError, TypeError) as exc:
            log.warning("engine_db_warmup_failed", error=str(exc))
            return total_loaded

        if total_loaded > 0:
            log.info(
                "engine_lanes_warmed_up",
                total_bars=total_loaded,
                contiguous_counts=warmed_summary,
            )
        return total_loaded

    def _may_publish(self, lane: VenueLane, signal: SignalEvent) -> bool:
        if signal.venue != lane.venue.value:
            return False
        if not self._ctrl.allows_new_orders_for(lane.venue):
            return False
        if signal.direction == SignalDirection.LONG:
            return not lane.portfolio.has_pending_buy(signal.symbol)
        if signal.direction == SignalDirection.SHORT:
            return lane.portfolio.has_long(signal.symbol)
        return False

    async def handle_bar(self, wire_bar: MarketDataEvent) -> bool:
        """Process one MarketDataEvent. Returns True if caller should XACK the stream entry."""
        if not self._leader.is_leader or self._ctrl.redis_degraded:
            return False

        bar = CanonicalBar.from_wire(wire_bar)
        if bar is None:
            self.metrics["bars_dropped_invalid_or_source"] += 1
            return True

        if bar.timeframe != self._settings.bar_timeframe:
            return True

        src = parse_source(bar.source)
        if src is None:
            return True
        venue = source_to_venue(src)
        if not in_universe(venue, bar.symbol, self._universe):
            return True

        if await self._dedupe.is_duplicate_or_mark(bar.event_id):
            self.metrics["bars_duplicate"] += 1
            return True

        lane = self._lanes[venue]
        lane.last_bar_ms = bar.timestamp
        try:
            await self.heartbeat.record_last_bar(venue, bar.timestamp)
        except (RedisError, OSError, TimeoutError) as exc:
            log.warning("ops_last_bar_write_failed", venue=venue.value, error=str(exc))

        accept_status = lane.buffer.accept(venue, bar, self._settings.bar_interval_ms)
        if accept_status == "DUPLICATE_OR_OOO":
            self.metrics["bars_ooo"] += 1
            return True
        if accept_status == "GAP_RESET":
            self.metrics["bars_gap"] += 1
            for strategy in lane.strategies:
                strategy.reset_symbol(bar.symbol)

        snapshot = self._sentiment.get_by_base(symbol_base(bar.symbol))
        candidates: list[SignalEvent] = []

        max_live_age_ms = self._settings.engine_max_live_bar_age_ms
        is_historical_warmup = False
        if max_live_age_ms > 0:
            bar_close_ms = bar.timestamp + self._settings.bar_interval_ms
            now_ms = int(time.time() * 1000)
            if (now_ms - bar_close_ms) > max_live_age_ms:
                is_historical_warmup = True

        for strategy in lane.strategies:
            if snapshot is not None:
                strategy.on_sentiment(snapshot.score)
            sig = strategy.on_bar(bar)

            if is_historical_warmup:
                continue
            if not self._ctrl.allows_new_orders_for(venue):
                continue
            if lane.buffer.count(venue, bar.symbol) < strategy.warmup_bars:
                continue
            if sig is None or sig.direction in (SignalDirection.FLAT, SignalDirection.HOLD):
                continue

            sig.venue = venue.value
            sig.source = src.value
            fused = self._fusion.apply(sig, snapshot, bar)
            if fused is None:
                continue
            if fused.venue != venue.value or fused.source != src.value:
                self.metrics["engine_retarget_blocked"] += 1
                raise RuntimeError("Fusion pipeline attempted to retarget venue/source — forbidden")

            fused.signal_id = signal_id(
                venue=venue.value,
                symbol=fused.symbol,
                bar_ts=fused.bar_timestamp,
                direction=fused.direction.value,
                strategy_name=fused.strategy_name,
            )
            fused.bar_event_id = bar.event_id
            candidates.append(fused)

        if is_historical_warmup:
            self.metrics["bars_warmup_only"] += 1
            return True

        if not candidates or not self._ctrl.allows_new_orders_for(venue):
            return True

        if not self._leader.is_leader or self._ctrl.redis_degraded:
            return False

        for cand in candidates:
            await self._signals_repo.insert(cand)
            await self._signals_pub.publish(to_trade_signal(cand))

        intent = self._allocator.pick(venue, bar.symbol, candidates)
        if intent is None:
            return True

        sized = self._sizer.size(intent, lane.portfolio, bar)
        if sized is None or not self._may_publish(lane, sized):
            return True

        if (
            not self._leader.is_leader
            or self._ctrl.redis_degraded
            or not self._ctrl.allows_new_orders_for(venue)
        ):
            return False

        order = to_order_request(
            sized,
            venue=venue.value,
            max_deviation_bps=self._settings.engine_max_deviation_bps,
            timestamp_ms=bar.timestamp,
        )
        if order.venue != venue.value:
            raise RuntimeError("Order venue mismatch — forbidden")

        lane.portfolio.register_outbound_intent(order)
        self._intents.remember(order.client_order_id, venue)
        await self._orders_pub.publish(venue, order)
        return True

    async def handle_report(self, report: ExecutionReportEvent) -> bool:
        """Apply ExecutionReportEvent strictly to its venue lane and check Option A kill scope."""
        resolved_venue: VenueId | None = None
        if report.venue:
            try:
                resolved_venue = VenueId(report.venue)
            except ValueError:
                resolved_venue = None
        if resolved_venue is None:
            resolved_venue = self._intents.lookup(report.client_order_id)
        if resolved_venue is None:
            log.warning(
                "report_unknown_venue_dropped",
                client_order_id=report.client_order_id,
                event_id=report.event_id,
            )
            return True

        self._lanes[resolved_venue].portfolio.apply_report(report)
        await self._ctrl.on_execution_report(report, resolved_venue)
        return True

    async def handle_sentiment(self, wire_sent: SentimentScoreEvent) -> bool:
        """Normalize and cache Agent 5 SentimentScoreEvent by canonical base asset."""
        score = SentimentScore.from_wire(wire_sent)
        if score is not None:
            self._sentiment.put(score)
        return True

    async def handle_emergency(self, cmd: EmergencyCommandEvent) -> bool:
        """Apply global or venue-scoped EmergencyCommandEvent."""
        await self._ctrl.on_command(cmd)
        return True

    async def _consume_stream(
        self,
        stream: str,
        model_cls: type[Any],
        handler: Callable[[Any], Any],
        *,
        block_ms: int | None,
        recover_pending: bool = False,
    ) -> None:
        group = self._settings.consumer_group
        consumer = self._settings.consumer_name

        if recover_pending:
            pending = await xautoclaim_envelopes(
                self._redis,
                stream,
                group,
                consumer,
                model_cls,
                min_idle_time_ms=10_000,
                count=20,
            )
            for entry_id, event in pending:
                if not self._leader.is_leader:
                    return
                if await handler(event):
                    await ack_envelopes(self._redis, stream, group, entry_id)

        entries = await read_group_envelopes(
            self._redis,
            stream,
            group,
            consumer,
            model_cls,
            count=20,
            block_ms=block_ms,
        )
        for entry_id, event in entries:
            if not self._leader.is_leader:
                return
            if await handler(event):
                await ack_envelopes(self._redis, stream, group, entry_id)

    async def run_consumers(self, stop_event: asyncio.Event) -> None:
        """Consume inbound streams under `cg-decision` ONLY while `lease:engine` is held."""
        recover_pending = True
        while not stop_event.is_set():
            if not self._leader.is_leader or self._ctrl.redis_degraded:
                recover_pending = True
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=0.2)
                except TimeoutError:
                    pass
                continue

            await self._consume_stream(
                CONTROL_EMERGENCY_STREAM,
                EmergencyCommandEvent,
                self.handle_emergency,
                block_ms=None,
                recover_pending=recover_pending,
            )
            await self._consume_stream(
                ORDERS_REPORTS_STREAM,
                ExecutionReportEvent,
                self.handle_report,
                block_ms=None,
                recover_pending=recover_pending,
            )
            await self._consume_stream(
                SENTIMENT_SCORES_STREAM,
                SentimentScoreEvent,
                self.handle_sentiment,
                block_ms=None,
                recover_pending=recover_pending,
            )
            await self._consume_stream(
                MARKET_BARS_STREAM,
                MarketDataEvent,
                self.handle_bar,
                block_ms=200,
                recover_pending=recover_pending,
            )
            recover_pending = False
