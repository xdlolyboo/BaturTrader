"use client";

import Link from "next/link";
import { useMemo } from "react";
import {
  cn,
  computeVenueBenchmarks,
  formatCurrency,
  formatLatencyMs,
  formatPrice,
  formatQty,
  formatSignedPct,
  formatUtcTimeShort,
} from "@/lib/format";
import { VENUE_BY_ID } from "@/lib/venues";
import type {
  ShowcaseExecution,
  ShowcaseOrder,
  ShowcaseSnapshot,
} from "@/types/showcase";

interface ExecutionBenchmarkTableProps {
  orders: ShowcaseOrder[];
  executions: ShowcaseExecution[];
  snapshots: ShowcaseSnapshot[];
}

export function ExecutionBenchmarkTable({
  orders,
  executions,
  snapshots,
}: ExecutionBenchmarkTableProps) {
  const benchmarks = useMemo(
    () => computeVenueBenchmarks(orders, executions, snapshots),
    [orders, executions, snapshots],
  );

  const recentOrders = useMemo(() => orders.slice(0, 12), [orders]);

  return (
    <section className="space-y-4">
      <div className="panel-surface rounded-xl p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3
              id="execution-benchmark-heading"
              className="text-sm font-semibold text-[#F1F5F9]"
            >
              Venue Execution Quality Matrix (24h)
            </h3>
            <p className="mt-0.5 text-xs text-[#8B95A5]">
              Order lifecycle latency, fill ratios, and fee telemetry isolated
              by sandbox quote currency.
            </p>
          </div>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby="execution-benchmark-heading"
          className="mt-3 overflow-x-auto rounded-lg border border-white/[0.06] focus:outline-none focus:ring-1 focus:ring-cyan-400/50"
        >
          <table className="w-full min-w-[680px] border-collapse text-left text-xs">
            <thead className="sticky top-0 bg-[#111827] text-[11px] font-medium uppercase tracking-wider text-[#8B95A5]">
              <tr>
                <th className="px-3.5 py-2.5">Venue</th>
                <th className="px-3.5 py-2.5">Quote</th>
                <th className="px-3.5 py-2.5 text-right">Total Orders</th>
                <th className="px-3.5 py-2.5 text-right">Filled</th>
                <th className="px-3.5 py-2.5 text-right">Rejected</th>
                <th className="px-3.5 py-2.5 text-right">Reject Rate</th>
                <th className="px-3.5 py-2.5 text-right">Avg Lifecycle</th>
                <th className="px-3.5 py-2.5 text-right">24h Fees</th>
                <th className="px-3.5 py-2.5 text-right">24h Return</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05] tabular-nums-mono">
              {benchmarks.map((row) => {
                const meta = VENUE_BY_ID[row.venue];
                return (
                  <tr
                    key={row.venue}
                    className="transition-colors hover:bg-white/[0.03]"
                  >
                    <td className="px-3.5 py-2.5 font-sans font-medium text-[#F1F5F9]">
                      <Link
                        href={`/venues/${row.venue}`}
                        className="inline-flex items-center gap-2 hover:text-cyan-300"
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: meta.accentHex }}
                          aria-hidden="true"
                        />
                        <span>{meta.label}</span>
                      </Link>
                    </td>
                    <td className="px-3.5 py-2.5">
                      <span className="rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 text-[10px] text-[#8B95A5]">
                        {row.quoteCurrency}
                      </span>
                    </td>
                    <td className="px-3.5 py-2.5 text-right text-[#F1F5F9]">
                      {row.totalOrders}
                    </td>
                    <td className="px-3.5 py-2.5 text-right text-emerald-300">
                      {row.filledOrders}
                    </td>
                    <td className="px-3.5 py-2.5 text-right text-rose-300">
                      {row.rejectedOrders}
                    </td>
                    <td className="px-3.5 py-2.5 text-right text-[#F1F5F9]">
                      {row.rejectRatePct.toFixed(1)}%
                    </td>
                    <td className="px-3.5 py-2.5 text-right text-cyan-300">
                      {formatLatencyMs(row.avgLifecycleMs)}
                    </td>
                    <td className="px-3.5 py-2.5 text-right text-[#8B95A5]">
                      {formatCurrency(row.totalFees24h, row.quoteCurrency, {
                        decimals: 4,
                      })}
                    </td>
                    <td
                      className={cn(
                        "px-3.5 py-2.5 text-right font-medium",
                        row.return24hPct === null
                          ? "text-[#8B95A5]"
                          : row.return24hPct >= 0
                            ? "text-emerald-300"
                            : "text-rose-300",
                      )}
                    >
                      {formatSignedPct(row.return24hPct)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Recent Order Lifecycle Ledger (Read-Only) */}
      <div className="panel-surface rounded-xl p-4">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3
              id="recent-orders-heading"
              className="text-sm font-semibold text-[#F1F5F9]"
            >
              Recent Order Lifecycle Snapshot
            </h3>
            <p className="mt-0.5 text-xs text-[#8B95A5]">
              Public read-only order states streamed from Supabase (`orders`).
            </p>
          </div>
          <span className="rounded bg-white/[0.04] px-2 py-0.5 text-[10px] text-[#8B95A5] tabular-nums-mono">
            Latest {recentOrders.length}
          </span>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby="recent-orders-heading"
          className="mt-3 overflow-x-auto rounded-lg border border-white/[0.06] focus:outline-none focus:ring-1 focus:ring-cyan-400/50"
        >
          <table className="w-full min-w-[640px] border-collapse text-left text-xs">
            <thead className="sticky top-0 bg-[#111827] text-[11px] font-medium uppercase tracking-wider text-[#8B95A5]">
              <tr>
                <th className="px-3.5 py-2">Time (UTC)</th>
                <th className="px-3.5 py-2">Venue</th>
                <th className="px-3.5 py-2">Symbol</th>
                <th className="px-3.5 py-2">Side</th>
                <th className="px-3.5 py-2">Type</th>
                <th className="px-3.5 py-2 text-right">Qty / Notional</th>
                <th className="px-3.5 py-2 text-right">Limit Price</th>
                <th className="px-3.5 py-2 text-right">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05] tabular-nums-mono">
              {recentOrders.length === 0 ? (
                <tr>
                  <td
                    colSpan={8}
                    className="px-3.5 py-6 text-center font-sans text-xs text-[#8B95A5]"
                  >
                    No orders recorded in the current 24h window yet.
                  </td>
                </tr>
              ) : (
                recentOrders.map((order) => {
                  const meta = VENUE_BY_ID[order.venue];
                  const statusUpper = order.status.toUpperCase();
                  return (
                    <tr
                      key={order.order_id}
                      className="hover:bg-white/[0.03]"
                    >
                      <td className="px-3.5 py-2 text-[#8B95A5]">
                        {formatUtcTimeShort(order.created_at)}
                      </td>
                      <td className="px-3.5 py-2 font-sans text-[#F1F5F9]">
                        <span className="inline-flex items-center gap-1.5">
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: meta?.accentHex }}
                            aria-hidden="true"
                          />
                          {meta?.shortCode ?? order.venue}
                        </span>
                      </td>
                      <td className="px-3.5 py-2 font-medium text-[#F1F5F9]">
                        {order.symbol}
                      </td>
                      <td className="px-3.5 py-2">
                        <span
                          className={cn(
                            "rounded px-1.5 py-0.5 text-[10px] font-semibold",
                            order.side === "BUY"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : "bg-rose-500/15 text-rose-300",
                          )}
                        >
                          {order.side}
                        </span>
                      </td>
                      <td className="px-3.5 py-2 text-[#8B95A5]">
                        {order.order_type} · {order.time_in_force}
                      </td>
                      <td className="px-3.5 py-2 text-right text-[#F1F5F9]">
                        {order.qty
                          ? formatQty(order.qty)
                          : order.notional
                            ? formatCurrency(
                                order.notional,
                                meta?.quoteCurrency ?? "USDT",
                                { showSuffix: false },
                              )
                            : "—"}
                      </td>
                      <td className="px-3.5 py-2 text-right text-[#8B95A5]">
                        {order.price ? formatPrice(order.price) : "MKT"}
                      </td>
                      <td className="px-3.5 py-2 text-right">
                        <span
                          className={cn(
                            "rounded px-1.5 py-0.5 text-[10px] font-medium uppercase",
                            statusUpper === "FILLED"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : statusUpper === "REJECTED"
                                ? "bg-rose-500/15 text-rose-300"
                                : statusUpper === "CANCELED"
                                  ? "bg-amber-500/15 text-amber-300"
                                  : "bg-cyan-500/15 text-cyan-300",
                          )}
                          title={order.reject_reason ?? undefined}
                        >
                          {statusUpper}
                        </span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
