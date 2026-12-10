"use client";

import { useMemo, useState } from "react";
import {
  cn,
  computeNormalizedReturnSeries,
  formatSignedPct,
} from "@/lib/format";
import { VENUES } from "@/lib/venues";
import type { ShowcaseSnapshot, VenueId } from "@/types/showcase";

interface NormalizedReturnChartProps {
  snapshots: ShowcaseSnapshot[];
}

const CHART_WIDTH = 720;
const CHART_HEIGHT = 220;
const PAD_LEFT = 48;
const PAD_RIGHT = 16;
const PAD_TOP = 16;
const PAD_BOTTOM = 24;

export function NormalizedReturnChart({
  snapshots,
}: NormalizedReturnChartProps) {
  const [visibleVenues, setVisibleVenues] = useState<Record<VenueId, boolean>>({
    alpaca_paper: true,
    binance_testnet: true,
    bybit_testnet: true,
    okx_demo: true,
  });

  const seriesByVenue = useMemo(
    () => computeNormalizedReturnSeries(snapshots),
    [snapshots],
  );

  const chartModel = useMemo(() => {
    const activePoints: { timeMs: number; pctReturn: number }[] = [];
    for (const v of VENUES) {
      if (!visibleVenues[v.id]) continue;
      for (const p of seriesByVenue[v.id]) {
        activePoints.push(p);
      }
    }

    if (activePoints.length < 2) return null;

    const minTime = Math.min(...activePoints.map((p) => p.timeMs));
    const maxTime = Math.max(...activePoints.map((p) => p.timeMs));
    const timeSpan = maxTime - minTime || 1;

    const rawMinY = Math.min(0, ...activePoints.map((p) => p.pctReturn));
    const rawMaxY = Math.max(0, ...activePoints.map((p) => p.pctReturn));
    const yPad = Math.max(0.25, (rawMaxY - rawMinY) * 0.15);
    const minY = rawMinY - yPad;
    const maxY = rawMaxY + yPad;
    const ySpan = maxY - minY || 1;

    const plotW = CHART_WIDTH - PAD_LEFT - PAD_RIGHT;
    const plotH = CHART_HEIGHT - PAD_TOP - PAD_BOTTOM;

    const toX = (t: number) => PAD_LEFT + ((t - minTime) / timeSpan) * plotW;
    const toY = (pct: number) =>
      PAD_TOP + plotH - ((pct - minY) / ySpan) * plotH;

    const zeroY = toY(0);
    const paths = VENUES.map((venue) => {
      const pts = seriesByVenue[venue.id];
      if (!visibleVenues[venue.id] || pts.length < 2) {
        return { venue, d: null, latestPct: pts[pts.length - 1]?.pctReturn ?? null };
      }
      const d = pts
        .map(
          (p, i) =>
            `${i === 0 ? "M" : "L"}${toX(p.timeMs).toFixed(1)},${toY(p.pctReturn).toFixed(1)}`,
        )
        .join(" ");
      return { venue, d, latestPct: pts[pts.length - 1]?.pctReturn ?? null };
    });

    const yTicks = [maxY, (maxY + minY) / 2, minY].map((val) => ({
      val,
      y: toY(val),
    }));

    return { zeroY, paths, yTicks, minTime, maxTime };
  }, [seriesByVenue, visibleVenues]);

  const toggleVenue = (id: VenueId) => {
    setVisibleVenues((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <section
      aria-labelledby="normalized-return-heading"
      className="panel-surface rounded-xl p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3
            id="normalized-return-heading"
            className="text-sm font-semibold text-[#F1F5F9]"
          >
            Normalized Cross-Venue Return (%)
          </h3>
          <p className="mt-0.5 text-xs text-[#8B95A5]">
            Indexed to 0.00% at window start so USD (Alpaca) and USDT (Binance ·
            Bybit · OKX) books compare cleanly without summing currencies.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {VENUES.map((venue) => {
            const pts = seriesByVenue[venue.id];
            const latestPct =
              pts.length > 0 ? pts[pts.length - 1].pctReturn : null;
            const active = visibleVenues[venue.id];

            return (
              <button
                key={venue.id}
                type="button"
                onClick={() => toggleVenue(venue.id)}
                aria-pressed={active}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors tabular-nums-mono",
                  active
                    ? "border-white/15 bg-white/[0.06] text-[#F1F5F9]"
                    : "border-white/[0.06] bg-transparent text-[#8B95A5] opacity-55 hover:opacity-90",
                )}
              >
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: venue.accentHex }}
                  aria-hidden="true"
                />
                <span>{venue.shortCode}</span>
                <span
                  className={cn(
                    latestPct === null
                      ? "text-[#8B95A5]"
                      : latestPct >= 0
                        ? "text-emerald-300"
                        : "text-rose-300",
                  )}
                >
                  {formatSignedPct(latestPct)}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="mt-4 h-[220px] w-full">
        {chartModel ? (
          <svg
            viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
            className="h-full w-full"
            role="img"
            aria-label="Normalized percentage return comparison across four paper venues"
          >
            {/* Horizontal gridlines & Y labels */}
            {chartModel.yTicks.map((tick, idx) => (
              <g key={idx}>
                <line
                  x1={PAD_LEFT}
                  x2={CHART_WIDTH - PAD_RIGHT}
                  y1={tick.y}
                  y2={tick.y}
                  stroke="rgba(255,255,255,0.06)"
                  strokeWidth="1"
                />
                <text
                  x={PAD_LEFT - 8}
                  y={tick.y + 3}
                  textAnchor="end"
                  fill="#8B95A5"
                  fontSize="10"
                  className="tabular-nums-mono"
                >
                  {tick.val >= 0 ? `+${tick.val.toFixed(2)}%` : `${tick.val.toFixed(2)}%`}
                </text>
              </g>
            ))}

            {/* 0.00% Baseline */}
            <line
              x1={PAD_LEFT}
              x2={CHART_WIDTH - PAD_RIGHT}
              y1={chartModel.zeroY}
              y2={chartModel.zeroY}
              stroke="rgba(255,255,255,0.22)"
              strokeDasharray="4 4"
              strokeWidth="1"
            />

            {/* Venue Return Lines */}
            {chartModel.paths.map(({ venue, d }) =>
              d ? (
                <path
                  key={venue.id}
                  d={d}
                  fill="none"
                  stroke={venue.accentHex}
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              ) : null,
            )}
          </svg>
        ) : (
          <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-white/[0.08] text-xs text-[#8B95A5]">
            Awaiting at least 2 equity snapshots per venue to plot normalized %
            returns.
          </div>
        )}
      </div>
    </section>
  );
}
