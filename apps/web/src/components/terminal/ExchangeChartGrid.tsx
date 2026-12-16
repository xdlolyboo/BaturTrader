"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { ArrowRight } from "lucide-react";
import {
  classifyHeartbeatFreshness,
  cn,
  formatPrice,
  formatSignedPct,
  normalizeAndSortCandles,
  parseDecimal,
  resolveVenueHeartbeat,
} from "@/lib/format";
import { getVenueSymbols, VENUES, type VenueMeta } from "@/lib/venues";
import type {
  ShowcaseCandle,
  ShowcaseExecution,
  ShowcaseHeartbeat,
  VenueId,
} from "@/types/showcase";

export type ChartLookback = "2H" | "6H" | "24H";

const LOOKBACK_SECONDS: Record<ChartLookback, number> = {
  "2H": 2 * 3600,
  "6H": 6 * 3600,
  "24H": 24 * 3600,
};

interface ExchangeChartGridProps {
  candles: ShowcaseCandle[];
  executions: ShowcaseExecution[];
  heartbeats: ShowcaseHeartbeat[];
  highlightedVenue?: VenueId | null;
}

interface ExchangeChartCardProps {
  venue: VenueMeta;
  allCandles: ShowcaseCandle[];
  executions: ShowcaseExecution[];
  heartbeat?: ShowcaseHeartbeat;
  lookback: ChartLookback;
  isHighlighted: boolean;
}

function formatAxisTime(timeSec: number): string {
  const d = new Date(timeSec * 1000);
  if (Number.isNaN(d.getTime())) return "--:--";
  return d.toISOString().slice(11, 16);
}

function formatCompactPrice(val: number, isUsd: boolean): string {
  const abs = Math.abs(val);
  const formatted = new Intl.NumberFormat("en-US", {
    minimumFractionDigits: abs >= 1000 ? 0 : 2,
    maximumFractionDigits: abs >= 1000 ? 0 : 2,
  }).format(val);
  return isUsd ? `$${formatted}` : formatted;
}

function ExchangeChartCard({
  venue,
  allCandles,
  executions,
  heartbeat,
  lookback,
  isHighlighted,
}: ExchangeChartCardProps) {
  const symbols = getVenueSymbols(venue.id);
  const [activeSymbol, setActiveSymbol] = useState<string>(symbols[0]);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const freshness = classifyHeartbeatFreshness(heartbeat);

  const series = useMemo(() => {
    const venueCandles = normalizeAndSortCandles(
      allCandles.filter(
        (c) => c.source === venue.source && c.symbol === activeSymbol,
      ),
    );
    if (venueCandles.length === 0) return [];
    const latestSec = venueCandles[venueCandles.length - 1].timeSec;
    const minSec = latestSec - LOOKBACK_SECONDS[lookback];
    const windowed = venueCandles.filter((c) => c.timeSec >= minSec);
    return windowed.length > 0 ? windowed : venueCandles.slice(-60);
  }, [allCandles, venue.source, activeSymbol, lookback]);

  const symbolExecs = useMemo(
    () =>
      executions.filter(
        (ex) => ex.venue === venue.id && ex.symbol === activeSymbol,
      ),
    [executions, venue.id, activeSymbol],
  );

  const chartGeometry = useMemo(() => {
    if (series.length === 0) return null;

    const width = 560;
    const height = 200;
    const padLeft = 10;
    const padRight = 60;
    const padTop = 16;
    const padBottom = 26;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;

    const closes = series.map((c) => c.close);
    const rawMin = Math.min(...closes);
    const rawMax = Math.max(...closes);
    const rawSpan = rawMax - rawMin;
    // Give flat series a subtle breathing margin so the line sits cleanly centered
    const margin = rawSpan > 0 ? rawSpan * 0.14 : Math.max(rawMax * 0.002, 1);
    const minVal = rawMin - margin;
    const maxVal = rawMax + margin;
    const span = maxVal - minVal || 1;

    const points = series.map((candle, idx) => {
      const x =
        series.length === 1
          ? padLeft + plotW / 2
          : padLeft + (idx / (series.length - 1)) * plotW;
      const y = padTop + plotH - ((candle.close - minVal) / span) * plotH;
      return { x, y, candle };
    });

    const linePath =
      points.length === 1
        ? `M${padLeft.toFixed(1)},${points[0].y.toFixed(1)} L${(padLeft + plotW).toFixed(1)},${points[0].y.toFixed(1)}`
        : points
            .map(
              (pt, idx) =>
                `${idx === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`,
            )
            .join(" ");

    const baselineY = padTop + plotH;
    const firstX = points.length === 1 ? padLeft : points[0].x;
    const lastX = points.length === 1 ? padLeft + plotW : points[points.length - 1].x;
    const areaPath = `${linePath} L${lastX.toFixed(1)},${baselineY.toFixed(1)} L${firstX.toFixed(1)},${baselineY.toFixed(1)} Z`;

    const minTime = series[0].timeSec;
    const maxTime = series[series.length - 1].timeSec;
    const timeSpan = Math.max(maxTime - minTime, 60);

    // Map agent BUY/SELL executions onto matching time coordinates on the line
    const markers = symbolExecs
      .map((ex) => {
        const ms = Date.parse(ex.ts);
        if (!Number.isFinite(ms)) return null;
        const sec = Math.floor(ms / 1000);
        if (sec < minTime - 60 || sec > maxTime + 60) return null;
        const fillPrice = parseDecimal(ex.price);
        const ratioX = Math.min(1, Math.max(0, (sec - minTime) / timeSpan));
        const x = padLeft + ratioX * plotW;
        const clampedVal =
          fillPrice !== null
            ? Math.min(maxVal, Math.max(minVal, fillPrice))
            : closes[closes.length - 1];
        const y = padTop + plotH - ((clampedVal - minVal) / span) * plotH;
        return { id: ex.exec_id, x, y, side: ex.side };
      })
      .filter((m): m is NonNullable<typeof m> => m !== null);

    const gridTicks = [maxVal, (maxVal + minVal) / 2, minVal].map((val, i) => ({
      val,
      y: padTop + (i / 2) * plotH,
    }));

    const timeTickIndices =
      series.length <= 1
        ? [0]
        : Array.from(
            new Set([
              0,
              Math.floor((series.length - 1) * 0.33),
              Math.floor((series.length - 1) * 0.66),
              series.length - 1,
            ]),
          );

    const timeTicks = timeTickIndices.map((idx) => ({
      x: points[idx].x,
      label: formatAxisTime(points[idx].candle.timeSec),
    }));

    return {
      width,
      height,
      padLeft,
      padRight,
      padTop,
      plotW,
      plotH,
      baselineY,
      points,
      linePath,
      areaPath,
      markers,
      gridTicks,
      timeTicks,
    };
  }, [series, symbolExecs]);

  const activeIndex =
    hoverIdx !== null && series[hoverIdx] ? hoverIdx : series.length - 1;
  const activeCandle = series.length > 0 ? series[activeIndex] : null;
  const firstCandle = series.length > 0 ? series[0] : null;

  const pctChange =
    firstCandle && activeCandle && firstCandle.close > 0
      ? ((activeCandle.close - firstCandle.close) / firstCandle.close) * 100
      : null;

  const hoveredPoint =
    hoverIdx !== null && chartGeometry?.points[hoverIdx]
      ? chartGeometry.points[hoverIdx]
      : null;

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!chartGeometry || chartGeometry.points.length === 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const relX = ((e.clientX - rect.left) / rect.width) * chartGeometry.width;
    const clampedX = Math.min(
      chartGeometry.padLeft + chartGeometry.plotW,
      Math.max(chartGeometry.padLeft, relX),
    );
    const ratio = (clampedX - chartGeometry.padLeft) / chartGeometry.plotW;
    const idx = Math.round(ratio * (chartGeometry.points.length - 1));
    setHoverIdx(Math.min(chartGeometry.points.length - 1, Math.max(0, idx)));
  };

  return (
    <article
      id={`chart-${venue.id}`}
      className={cn(
        "panel-surface flex flex-col justify-between rounded-[24px] p-5 sm:p-6 transition-shadow",
        isHighlighted && "ring-2 ring-[#111318]/15",
      )}
    >
      {/* Top Header: Exchange Name + Live Status + BTC/ETH Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <span
            className="flex h-8 w-8 items-center justify-center rounded-full text-xs font-bold text-white"
            style={{ backgroundColor: venue.chartStrokeHex }}
            aria-hidden="true"
          >
            {venue.displayName.slice(0, 2).toUpperCase()}
          </span>
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-base font-semibold text-[#111318]">
                {venue.displayName}
              </h3>
              <span
                className={cn(
                  "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium",
                  freshness === "live"
                    ? "bg-[#DCFCE7] text-[#15803D]"
                    : freshness === "paused" || freshness === "stale"
                      ? "bg-amber-100 text-amber-800"
                      : freshness === "offline" || freshness === "killed"
                        ? "bg-rose-50 text-rose-700"
                        : "bg-slate-100 text-slate-600",
                )}
              >
                <span
                  className={cn(
                    "h-1.5 w-1.5 rounded-full",
                    freshness === "live"
                      ? "bg-emerald-500"
                      : freshness === "paused" || freshness === "stale"
                        ? "bg-amber-500"
                        : freshness === "offline" || freshness === "killed"
                          ? "bg-rose-500"
                          : "bg-slate-400",
                  )}
                  aria-hidden="true"
                />
                <span>
                  {freshness === "live"
                    ? "Live"
                    : freshness === "offline"
                      ? "Offline"
                      : freshness === "paused"
                        ? "Paused"
                        : freshness === "killed"
                          ? "Stopped"
                          : "Standby"}
                </span>
              </span>
            </div>
          </div>
        </div>

        {/* Clean Soft BTC / ETH Pill Toggle */}
        <div
          role="group"
          aria-label={`${venue.displayName} coin selector`}
          className="inline-flex rounded-full bg-[#F1F3F8] p-1"
        >
          {symbols.map((sym) => {
            const coin = sym.split("/")[0];
            const active = activeSymbol === sym;
            return (
              <button
                key={sym}
                type="button"
                onClick={() => {
                  setActiveSymbol(sym);
                  setHoverIdx(null);
                }}
                aria-pressed={active}
                className={cn(
                  "rounded-full px-3 py-1 text-xs font-medium transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111318]",
                  active
                    ? "bg-white text-[#111318] shadow-xs"
                    : "text-[#6B7280] hover:text-[#111318]",
                )}
              >
                {coin}
              </button>
            );
          })}
        </div>
      </div>

      {/* Price Readout Row */}
      <div className="mt-4 flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2.5">
          <span className="text-2xl font-semibold tracking-tight text-[#111318] tabular-nums-sans">
            {activeCandle
              ? formatPrice(activeCandle.close, venue.quoteCurrency)
              : "—"}
          </span>

          {pctChange !== null ? (
            <span
              className={cn(
                "inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium tabular-nums-sans",
                pctChange >= 0
                  ? "bg-[#DCFCE7] text-[#15803D]"
                  : "bg-[#FFE4E6] text-[#BE123C]",
              )}
            >
              {formatSignedPct(pctChange)}
            </span>
          ) : null}
        </div>

        <span className="text-xs text-[#7C8496] tabular-nums-sans">
          {activeSymbol} ·{" "}
          {hoveredPoint
            ? `${formatAxisTime(hoveredPoint.candle.timeSec)} UTC`
            : freshness === "offline"
              ? "Offline"
              : `${lookback} live`}
        </span>
      </div>

      {/* Soft Area/Line Price Chart */}
      <div className="mt-3 h-[200px] w-full">
        {chartGeometry ? (
          <svg
            viewBox={`0 0 ${chartGeometry.width} ${chartGeometry.height}`}
            className="h-full w-full select-none touch-pan-y"
            role="img"
            aria-label={`${venue.displayName} ${activeSymbol} live price chart`}
            onPointerMove={handlePointerMove}
            onPointerLeave={() => setHoverIdx(null)}
          >
            <defs>
              <linearGradient
                id={`soft-fill-${venue.id}`}
                x1="0"
                x2="0"
                y1="0"
                y2="1"
              >
                <stop
                  offset="0%"
                  stopColor={venue.chartStrokeHex}
                  stopOpacity="0.18"
                />
                <stop
                  offset="100%"
                  stopColor={venue.chartStrokeHex}
                  stopOpacity="0.01"
                />
              </linearGradient>
            </defs>

            {/* Minimal Horizontal Dashed Gridlines + Right Price Labels */}
            {chartGeometry.gridTicks.map((tick, idx) => (
              <g key={idx}>
                <line
                  x1={chartGeometry.padLeft}
                  x2={chartGeometry.padLeft + chartGeometry.plotW}
                  y1={tick.y}
                  y2={tick.y}
                  stroke="rgba(15, 23, 42, 0.06)"
                  strokeDasharray="3 4"
                />
                <text
                  x={chartGeometry.width - 4}
                  y={tick.y + 3.5}
                  textAnchor="end"
                  fill="#8B92A5"
                  fontSize="10"
                  className="tabular-nums-sans"
                >
                  {formatCompactPrice(tick.val, venue.quoteCurrency === "USD")}
                </text>
              </g>
            ))}

            {/* Soft Area Fill */}
            <path
              d={chartGeometry.areaPath}
              fill={`url(#soft-fill-${venue.id})`}
            />

            {/* Crisp Price Curve */}
            <path
              d={chartGeometry.linePath}
              fill="none"
              stroke={venue.chartStrokeHex}
              strokeWidth="2.25"
              strokeLinecap="round"
              strokeLinejoin="round"
            />

            {/* Live Endpoint Dot */}
            {!hoveredPoint && chartGeometry.points.length > 0 ? (
              <g>
                <circle
                  cx={chartGeometry.points[chartGeometry.points.length - 1].x}
                  cy={chartGeometry.points[chartGeometry.points.length - 1].y}
                  r="6"
                  fill={venue.chartStrokeHex}
                  fillOpacity="0.18"
                />
                <circle
                  cx={chartGeometry.points[chartGeometry.points.length - 1].x}
                  cy={chartGeometry.points[chartGeometry.points.length - 1].y}
                  r="3.2"
                  fill={venue.chartStrokeHex}
                  stroke="#FFFFFF"
                  strokeWidth="1.5"
                />
              </g>
            ) : null}

            {/* Agent BUY / SELL Execution Dots */}
            {chartGeometry.markers.map((m) => (
              <circle
                key={m.id}
                cx={m.x}
                cy={m.y}
                r="4.5"
                fill={m.side === "BUY" ? "#16A34A" : "#E11D48"}
                stroke="#FFFFFF"
                strokeWidth="2"
              />
            ))}

            {/* Hover Guide Line & Active Point */}
            {hoveredPoint ? (
              <g>
                <line
                  x1={hoveredPoint.x}
                  x2={hoveredPoint.x}
                  y1={chartGeometry.padTop}
                  y2={chartGeometry.baselineY}
                  stroke="rgba(17, 19, 24, 0.2)"
                  strokeDasharray="2 3"
                />
                <circle
                  cx={hoveredPoint.x}
                  cy={hoveredPoint.y}
                  r="5"
                  fill="#111318"
                  stroke="#FFFFFF"
                  strokeWidth="2"
                />
              </g>
            ) : null}

            {/* Bottom Time Labels */}
            {chartGeometry.timeTicks.map((t, idx) => (
              <text
                key={idx}
                x={t.x}
                y={chartGeometry.height - 6}
                textAnchor={
                  idx === 0
                    ? "start"
                    : idx === chartGeometry.timeTicks.length - 1
                      ? "end"
                      : "middle"
                }
                fill="#9CA3AF"
                fontSize="10"
                className="tabular-nums-sans"
              >
                {t.label}
              </text>
            ))}
          </svg>
        ) : (
          <div className="flex h-full flex-col items-center justify-center rounded-2xl bg-[#F7F8FC] px-4 text-center">
            {freshness === "offline" ? (
              <>
                <span className="text-xs font-medium text-rose-700">
                  {venue.displayName} is currently offline
                </span>
                <span className="mt-1 text-[11px] text-[#9CA3AF]">
                  Live market feed and trading are paused for {venue.displayName}
                </span>
              </>
            ) : (
              <>
                <span className="text-xs font-medium text-[#525866]">
                  Listening for live {activeSymbol} prices
                </span>
                <span className="mt-1 text-[11px] text-[#9CA3AF]">
                  Updates automatically every minute from {venue.displayName}
                </span>
              </>
            )}
          </div>
        )}
      </div>

      {/* Clean Card Footer */}
      <div className="mt-3 flex items-center justify-between border-t border-black/[0.05] pt-3 text-xs text-[#7C8496]">
        <span>
          {symbolExecs.length > 0
            ? `${symbolExecs.length} agent ${symbolExecs.length === 1 ? "trade" : "trades"} shown`
            : freshness === "offline" && series.length === 0
              ? "Offline · Feed paused"
              : `${series.length} live price updates`}
        </span>

        <Link
          href={`/venues/${venue.id}`}
          className="inline-flex items-center gap-1 font-medium text-[#111318] transition-colors hover:text-[#525866] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111318] rounded-md"
        >
          <span>Details</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
    </article>
  );
}

export function ExchangeChartGrid({
  candles,
  executions,
  heartbeats,
  highlightedVenue = null,
}: ExchangeChartGridProps) {
  const [lookback, setLookback] = useState<ChartLookback>("6H");

  return (
    <section id="charts" aria-labelledby="exchange-charts-heading" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2
            id="exchange-charts-heading"
            className="text-lg font-semibold tracking-tight text-[#111318]"
          >
            Live Exchange Charts
          </h2>
          <p className="mt-0.5 text-xs text-[#6B7280] sm:text-sm">
            Real-time price movement and executed agent trades on every exchange.
          </p>
        </div>

        {/* Soft White Segmented Lookback Selector */}
        <div
          role="group"
          aria-label="Chart timeframe"
          className="inline-flex items-center gap-1 rounded-full border border-black/[0.06] bg-white p-1 shadow-xs"
        >
          {(["2H", "6H", "24H"] as const).map((windowOption) => (
            <button
              key={windowOption}
              type="button"
              onClick={() => setLookback(windowOption)}
              aria-pressed={lookback === windowOption}
              className={cn(
                "rounded-full px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111318]",
                lookback === windowOption
                  ? "bg-[#111318] text-white"
                  : "text-[#6B7280] hover:text-[#111318]",
              )}
            >
              {windowOption}
            </button>
          ))}
        </div>
      </div>

      {/* 2x2 Grid — One Clean Chart for Every Exchange */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {VENUES.map((venue) => (
          <ExchangeChartCard
            key={venue.id}
            venue={venue}
            allCandles={candles}
            executions={executions}
            heartbeat={resolveVenueHeartbeat(heartbeats, venue.id)}
            lookback={lookback}
            isHighlighted={highlightedVenue === venue.id}
          />
        ))}
      </div>
    </section>
  );
}
