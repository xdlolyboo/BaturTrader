"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { startTransition, useMemo, useState } from "react";
import { ArrowLeft, Eye, EyeOff, ShieldCheck } from "lucide-react";
import { TelemetryHeader } from "@/components/layout/TelemetryHeader";
import {
  classifyHeartbeatFreshness,
  cn,
  formatCurrency,
  formatPrice,
  formatQty,
  formatRelativeAge,
  formatUtcTimeShort,
  parseDecimal,
  resolveVenueHeartbeat,
} from "@/lib/format";
import { getVenueSymbols, VENUE_BY_ID } from "@/lib/venues";
import type { VenueDeepDiveState } from "@/types/showcase";

function VenueChartSkeleton() {
  return (
    <div
      className="flex h-[400px] w-full items-center justify-center rounded-b-[24px] bg-white text-xs text-[#7C8496]"
      aria-busy="true"
    >
      Loading exchange chart…
    </div>
  );
}

const LiveCandleChart = dynamic(
  () =>
    import("@/components/terminal/LiveCandleChart").then(
      (mod) => mod.LiveCandleChart,
    ),
  {
    ssr: false,
    loading: () => <VenueChartSkeleton />,
  },
);

interface VenueDeepDiveClientProps {
  data: VenueDeepDiveState;
}

export function VenueDeepDiveClient({ data }: VenueDeepDiveClientProps) {
  const meta = VENUE_BY_ID[data.venue];
  const symbols = getVenueSymbols(data.venue);

  const [activeSymbol, setActiveSymbol] = useState<string>(symbols[0]);
  const [showMarkers, setShowMarkers] = useState<boolean>(true);
  const [tab, setTab] = useState<"executions" | "orders">("executions");

  const candles = useMemo(
    () => data.candlesBySymbol[activeSymbol] ?? [],
    [data.candlesBySymbol, activeSymbol],
  );

  const symbolExecutions = useMemo(
    () => data.executions.filter((ex) => ex.symbol === activeSymbol),
    [data.executions, activeSymbol],
  );

  const latestSnapshot =
    data.snapshots.length > 0
      ? data.snapshots[data.snapshots.length - 1]
      : null;

  const hb = resolveVenueHeartbeat(data.heartbeats, data.venue);
  const freshness = classifyHeartbeatFreshness(hb);

  const equityCurve = useMemo(() => {
    if (data.snapshots.length < 2) return null;
    const width = 640;
    const height = 180;
    const padX = 56;
    const padY = 18;

    const eqVals = data.snapshots
      .map((s) => parseDecimal(s.equity))
      .filter((v): v is number => v !== null);
    const cashVals = data.snapshots
      .map((s) => parseDecimal(s.cash))
      .filter((v): v is number => v !== null);
    if (eqVals.length < 2) return null;

    const allVals = [...eqVals, ...cashVals];
    const minVal = Math.min(...allVals);
    const maxVal = Math.max(...allVals);
    const span = maxVal - minVal || 1;
    const plotW = width - padX - 16;
    const plotH = height - padY * 2;

    const toPath = (vals: number[]) =>
      vals
        .map((v, idx) => {
          const x = padX + (idx / (vals.length - 1)) * plotW;
          const y = padY + plotH - ((v - minVal) / span) * plotH;
          return `${idx === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
        })
        .join(" ");

    return {
      width,
      height,
      padX,
      equityPath: toPath(eqVals),
      cashPath: cashVals.length >= 2 ? toPath(cashVals) : null,
      minVal,
      maxVal,
      midVal: (minVal + maxVal) / 2,
      padY,
      plotH,
    };
  }, [data.snapshots]);

  return (
    <div className="min-h-screen flex flex-col">
      <TelemetryHeader
        heartbeats={data.heartbeats}
        realtimeStatus={
          data.configured && freshness === "live" ? "live" : "standby"
        }
        activeRoute="venue"
      />

      <main className="mx-auto w-full max-w-[1320px] flex-1 space-y-6 px-4 pb-12 pt-3 sm:px-6">
        {/* Back link & Exchange Title */}
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 text-xs font-medium text-[#525866] hover:text-[#111318]"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Back to Overview</span>
            </Link>

            <div className="flex flex-wrap items-center gap-3">
              <span
                className="flex h-10 w-10 items-center justify-center rounded-full text-xs font-bold text-white"
                style={{ backgroundColor: meta.chartStrokeHex }}
                aria-hidden="true"
              >
                {meta.displayName.slice(0, 2).toUpperCase()}
              </span>
              <h1 className="text-2xl font-semibold tracking-tight text-[#111318] sm:text-3xl">
                {meta.displayName}
              </h1>
              <span className="rounded-full bg-white px-3 py-1 text-xs font-medium text-[#525866] border border-black/[0.06]">
                {meta.accountType}
              </span>
              <span
                className={cn(
                  "rounded-full px-3 py-1 text-xs font-medium",
                  freshness === "live"
                    ? "bg-[#DCFCE7] text-[#15803D]"
                    : freshness === "paused" || freshness === "stale"
                      ? "bg-amber-100 text-amber-800"
                      : freshness === "offline" || freshness === "killed"
                        ? "bg-rose-50 text-rose-700"
                        : "bg-slate-100 text-slate-600",
                )}
              >
                {freshness === "live"
                  ? "Active"
                  : freshness === "offline"
                    ? "Offline"
                    : freshness === "paused"
                      ? "Paused"
                      : freshness === "killed"
                        ? "Stopped"
                        : "Standby"}
                {hb ? ` · ${formatRelativeAge(hb.updated_at)}` : null}
              </span>
            </div>
          </div>

          <div className="inline-flex items-center gap-2 rounded-full border border-black/[0.06] bg-white px-4 py-2 text-xs font-medium text-[#525866] shadow-xs">
            <ShieldCheck
              className="h-4 w-4 text-emerald-600"
              aria-hidden="true"
            />
            <span>Simulated Demo Account · Read-Only</span>
          </div>
        </div>

        {/* Clean 4-Card Summary Row */}
        <section
          aria-label="Account summary"
          className="grid grid-cols-2 gap-4 lg:grid-cols-4"
        >
          <div className="panel-surface rounded-[24px] p-5">
            <div className="text-xs font-medium text-[#7C8496]">
              Simulated Balance
            </div>
            <div className="mt-2 text-xl font-semibold text-[#111318] tabular-nums-sans">
              {latestSnapshot
                ? formatCurrency(latestSnapshot.equity, meta.quoteCurrency)
                : "—"}
            </div>
          </div>
          <div className="panel-surface rounded-[24px] p-5">
            <div className="text-xs font-medium text-[#7C8496]">
              Available Cash
            </div>
            <div className="mt-2 text-xl font-semibold text-[#111318] tabular-nums-sans">
              {latestSnapshot
                ? formatCurrency(latestSnapshot.cash, meta.quoteCurrency)
                : "—"}
            </div>
          </div>
          <div className="panel-surface rounded-[24px] p-5">
            <div className="text-xs font-medium text-[#7C8496]">
              Unrealized P&amp;L
            </div>
            <div
              className={cn(
                "mt-2 text-xl font-semibold tabular-nums-sans",
                (parseDecimal(latestSnapshot?.unrealized_pnl) ?? 0) >= 0
                  ? "text-[#15803D]"
                  : "text-[#BE123C]",
              )}
            >
              {latestSnapshot
                ? formatCurrency(
                    latestSnapshot.unrealized_pnl,
                    meta.quoteCurrency,
                    { signed: true },
                  )
                : "—"}
            </div>
          </div>
          <div className="panel-surface rounded-[24px] p-5">
            <div className="text-xs font-medium text-[#7C8496]">
              Recorded Trades
            </div>
            <div className="mt-2 text-xl font-semibold text-[#111318] tabular-nums-sans">
              {data.executions.length}
            </div>
          </div>
        </section>

        {/* Detailed Interactive Candlestick Chart */}
        <section className="panel-surface rounded-[24px] overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-black/[0.05] px-5 py-4">
            <div className="flex items-center gap-3">
              <div className="inline-flex rounded-full bg-[#F1F3F8] p-1">
                {symbols.map((sym) => (
                  <button
                    key={sym}
                    type="button"
                    onClick={() => startTransition(() => setActiveSymbol(sym))}
                    aria-pressed={activeSymbol === sym}
                    className={cn(
                      "rounded-full px-3.5 py-1 text-xs font-medium transition-all",
                      activeSymbol === sym
                        ? "bg-white text-[#111318] shadow-xs"
                        : "text-[#6B7280] hover:text-[#111318]",
                    )}
                  >
                    {sym}
                  </button>
                ))}
              </div>
              <span className="text-xs text-[#7C8496]">
                1-minute candlesticks
              </span>
            </div>

            <button
              type="button"
              onClick={() => setShowMarkers((prev) => !prev)}
              aria-pressed={showMarkers}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors",
                showMarkers
                  ? "border-emerald-200 bg-[#DCFCE7] text-[#15803D]"
                  : "border-black/[0.08] bg-[#F7F8FC] text-[#6B7280] hover:text-[#111318]",
              )}
            >
              {showMarkers ? (
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>Trade Markers</span>
            </button>
          </div>

          <LiveCandleChart
            candles={candles}
            executions={symbolExecutions}
            latestTick={null}
            showMarkers={showMarkers}
            emptyLabel={
              !data.configured
                ? "Demo Mode · Waiting for feed"
                : freshness === "offline"
                  ? `${meta.displayName} is currently offline · Live feed paused`
                  : `Waiting for ${meta.displayName} ${activeSymbol} prices`
            }
          />
        </section>

        {/* Account Balance History + Exchange Notes */}
        <section className="grid grid-cols-1 gap-5 lg:grid-cols-3">
          <div className="panel-surface rounded-[24px] p-5 sm:p-6 lg:col-span-2">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-[#111318]">
                Account Balance History ({meta.quoteCurrency})
              </h2>
              <div className="flex items-center gap-3 text-xs text-[#7C8496]">
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: meta.chartStrokeHex }}
                  />
                  Total Balance
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-slate-400" />
                  Cash
                </span>
              </div>
            </div>

            <div className="mt-4 h-[180px] w-full">
              {equityCurve ? (
                <svg
                  viewBox={`0 0 ${equityCurve.width} ${equityCurve.height}`}
                  className="h-full w-full"
                  role="img"
                  aria-label={`${meta.displayName} balance history`}
                >
                  {[
                    equityCurve.maxVal,
                    equityCurve.midVal,
                    equityCurve.minVal,
                  ].map((val, idx) => {
                    const y =
                      equityCurve.padY + (idx / 2) * equityCurve.plotH;
                    return (
                      <g key={idx}>
                        <line
                          x1={equityCurve.padX}
                          x2={equityCurve.width - 16}
                          y1={y}
                          y2={y}
                          stroke="rgba(15,23,42,0.06)"
                          strokeDasharray="3 4"
                        />
                        <text
                          x={equityCurve.padX - 8}
                          y={y + 3.5}
                          textAnchor="end"
                          fill="#8B92A5"
                          fontSize="10"
                          className="tabular-nums-sans"
                        >
                          {Math.round(val).toLocaleString("en-US")}
                        </text>
                      </g>
                    );
                  })}
                  {equityCurve.cashPath ? (
                    <path
                      d={equityCurve.cashPath}
                      fill="none"
                      stroke="#94A3B8"
                      strokeDasharray="4 4"
                      strokeWidth="1.5"
                    />
                  ) : null}
                  <path
                    d={equityCurve.equityPath}
                    fill="none"
                    stroke={meta.chartStrokeHex}
                    strokeWidth="2.25"
                    strokeLinecap="round"
                  />
                </svg>
              ) : (
                <div className="flex h-full items-center justify-center rounded-2xl bg-[#F7F8FC] text-xs text-[#7C8496]">
                  {freshness === "offline"
                    ? `${meta.displayName} is currently offline · Balance snapshots paused`
                    : `Collecting balance snapshots for ${meta.displayName}…`}
                </div>
              )}
            </div>
          </div>

          <div className="panel-surface flex flex-col justify-between rounded-[24px] p-5 sm:p-6">
            <div>
              <h2 className="text-base font-semibold text-[#111318]">
                Exchange Overview
              </h2>
              <dl className="mt-4 space-y-3 text-xs">
                <div>
                  <dt className="text-[#7C8496]">Traded Markets</dt>
                  <dd className="mt-0.5 font-medium text-[#111318]">
                    {symbols.join(" & ")}
                  </dd>
                </div>
                <div>
                  <dt className="text-[#7C8496]">Account Currency</dt>
                  <dd className="mt-0.5 font-medium text-[#111318]">
                    {meta.quoteCurrency} (isolated from other currencies)
                  </dd>
                </div>
                <div>
                  <dt className="text-[#7C8496]">Safety Isolation</dt>
                  <dd className="mt-0.5 leading-relaxed text-[#525866]">
                    Connected exclusively to {meta.displayName}&apos;s official
                    sandbox environment. Real money cannot be traded.
                  </dd>
                </div>
              </dl>
            </div>
          </div>
        </section>

        {/* Trade & Order History */}
        <section className="panel-surface rounded-[24px] p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2
              id="venue-history-heading"
              className="text-base font-semibold text-[#111318]"
            >
              {meta.displayName} Activity History
            </h2>

            <div className="inline-flex rounded-full bg-[#F1F3F8] p-1">
              <button
                type="button"
                onClick={() => setTab("executions")}
                className={cn(
                  "rounded-full px-3.5 py-1 text-xs font-medium transition-all",
                  tab === "executions"
                    ? "bg-white text-[#111318] shadow-xs"
                    : "text-[#6B7280] hover:text-[#111318]",
                )}
              >
                Trades ({data.executions.length})
              </button>
              <button
                type="button"
                onClick={() => setTab("orders")}
                className={cn(
                  "rounded-full px-3.5 py-1 text-xs font-medium transition-all",
                  tab === "orders"
                    ? "bg-white text-[#111318] shadow-xs"
                    : "text-[#6B7280] hover:text-[#111318]",
                )}
              >
                Orders ({data.orders.length})
              </button>
            </div>
          </div>

          <div
            tabIndex={0}
            role="region"
            aria-labelledby="venue-history-heading"
            className="mt-4 max-h-[420px] overflow-auto rounded-2xl border border-black/[0.05]"
          >
            {tab === "executions" ? (
              <table className="w-full min-w-[600px] border-collapse text-left text-xs">
                <thead className="sticky top-0 bg-[#F7F8FC] text-[11px] font-medium text-[#7C8496]">
                  <tr>
                    <th className="px-4 py-3">Time (UTC)</th>
                    <th className="px-4 py-3">Pair</th>
                    <th className="px-4 py-3">Action</th>
                    <th className="px-4 py-3 text-right">Fill Price</th>
                    <th className="px-4 py-3 text-right">Amount</th>
                    <th className="px-4 py-3 text-right">Fee</th>
                    <th className="px-4 py-3 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-black/[0.05] tabular-nums-sans">
                  {data.executions.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-4 py-10 text-center text-[#7C8496]"
                      >
                        No completed trades on {meta.displayName} yet.
                      </td>
                    </tr>
                  ) : (
                    data.executions.map((ex) => (
                      <tr key={ex.exec_id} className="hover:bg-[#F8F9FC]">
                        <td className="px-4 py-3 text-[#7C8496]">
                          {formatUtcTimeShort(ex.ts)}
                        </td>
                        <td className="px-4 py-3 font-medium text-[#111318]">
                          {ex.symbol}
                        </td>
                        <td className="px-4 py-3">
                          <span
                            className={cn(
                              "rounded-full px-2.5 py-0.5 text-[11px] font-medium",
                              ex.side === "BUY"
                                ? "bg-[#DCFCE7] text-[#15803D]"
                                : "bg-[#FFE4E6] text-[#BE123C]",
                            )}
                          >
                            {ex.side}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right font-medium text-[#111318]">
                          {formatPrice(ex.price, meta.quoteCurrency)}
                        </td>
                        <td className="px-4 py-3 text-right text-[#111318]">
                          {formatQty(ex.qty)}
                        </td>
                        <td className="px-4 py-3 text-right text-[#7C8496]">
                          {Number(ex.fee).toFixed(5)}
                        </td>
                        <td className="px-4 py-3 text-right font-medium text-[#15803D]">
                          {ex.status}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            ) : (
              <table className="w-full min-w-[640px] border-collapse text-left text-xs">
                <thead className="sticky top-0 bg-[#F7F8FC] text-[11px] font-medium text-[#7C8496]">
                  <tr>
                    <th className="px-4 py-3">Created (UTC)</th>
                    <th className="px-4 py-3">Pair</th>
                    <th className="px-4 py-3">Action</th>
                    <th className="px-4 py-3">Type</th>
                    <th className="px-4 py-3 text-right">Amount</th>
                    <th className="px-4 py-3 text-right">Price</th>
                    <th className="px-4 py-3 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-black/[0.05] tabular-nums-sans">
                  {data.orders.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-4 py-10 text-center text-[#7C8496]"
                      >
                        No orders submitted on {meta.displayName} yet.
                      </td>
                    </tr>
                  ) : (
                    data.orders.map((order) => (
                      <tr key={order.order_id} className="hover:bg-[#F8F9FC]">
                        <td className="px-4 py-3 text-[#7C8496]">
                          {formatUtcTimeShort(order.created_at)}
                        </td>
                        <td className="px-4 py-3 font-medium text-[#111318]">
                          {order.symbol}
                        </td>
                        <td className="px-4 py-3">
                          <span
                            className={cn(
                              "rounded-full px-2.5 py-0.5 text-[11px] font-medium",
                              order.side === "BUY"
                                ? "bg-[#DCFCE7] text-[#15803D]"
                                : "bg-[#FFE4E6] text-[#BE123C]",
                            )}
                          >
                            {order.side}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-[#7C8496]">
                          {order.order_type}
                        </td>
                        <td className="px-4 py-3 text-right text-[#111318]">
                          {order.qty
                            ? formatQty(order.qty)
                            : order.notional ?? "—"}
                        </td>
                        <td className="px-4 py-3 text-right text-[#7C8496]">
                          {order.price ? formatPrice(order.price) : "Market"}
                        </td>
                        <td className="px-4 py-3 text-right font-medium text-[#111318]">
                          {order.status}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
