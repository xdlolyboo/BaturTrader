"use client";

import { useMemo } from "react";
import {
  classifyHeartbeatFreshness,
  cn,
  computeCurrencyIsolatedTotals,
  computeVenueBenchmarks,
  formatCurrency,
  formatLatencyMs,
  formatPrice,
  formatSignedPct,
  resolveVenueHeartbeat,
} from "@/lib/format";
import { VENUES } from "@/lib/venues";
import type {
  CandleSource,
  QuoteCurrency,
  ShowcaseCandle,
  ShowcaseExecution,
  ShowcaseHeartbeat,
  ShowcaseOrder,
  ShowcaseSnapshot,
} from "@/types/showcase";

interface PriceTickerRibbonProps {
  candles: ShowcaseCandle[];
  snapshots: ShowcaseSnapshot[];
  orders: ShowcaseOrder[];
  executions: ShowcaseExecution[];
  heartbeats: ShowcaseHeartbeat[];
  latestCandleTick: ShowcaseCandle | null;
}

interface TickerSpec {
  id: string;
  label: string;
  symbol: string;
  sources: CandleSource[];
  currency: QuoteCurrency;
}

const TICKER_SPECS: readonly TickerSpec[] = [
  {
    id: "btc-usd",
    label: "BTC/USD · ALP",
    symbol: "BTC/USD",
    sources: ["ALPACA"],
    currency: "USD",
  },
  {
    id: "eth-usd",
    label: "ETH/USD · ALP",
    symbol: "ETH/USD",
    sources: ["ALPACA"],
    currency: "USD",
  },
  {
    id: "btc-usdt",
    label: "BTC/USDT · CEX",
    symbol: "BTC/USDT",
    sources: ["BINANCE", "BYBIT", "OKX"],
    currency: "USDT",
  },
  {
    id: "eth-usdt",
    label: "ETH/USDT · CEX",
    symbol: "ETH/USDT",
    sources: ["BINANCE", "BYBIT", "OKX"],
    currency: "USDT",
  },
];

export function PriceTickerRibbon({
  candles,
  snapshots,
  orders,
  executions,
  heartbeats,
  latestCandleTick,
}: PriceTickerRibbonProps) {
  const tickerItems = useMemo(() => {
    return TICKER_SPECS.map((spec) => {
      const matching = candles
        .filter(
          (c) => c.symbol === spec.symbol && spec.sources.includes(c.source),
        )
        .sort((a, b) => a.timeSec - b.timeSec);

      const latest = matching[matching.length - 1] ?? null;
      let delta1hPct: number | null = null;
      if (latest) {
        const targetSec = latest.timeSec - 3600;
        const refCandle =
          matching.find((c) => c.timeSec >= targetSec) ?? matching[0];
        if (refCandle && refCandle.close > 0) {
          delta1hPct = ((latest.close - refCandle.close) / refCandle.close) * 100;
        }
      }

      const isFlashing =
        latestCandleTick !== null &&
        latestCandleTick.symbol === spec.symbol &&
        spec.sources.includes(latestCandleTick.source);

      return {
        ...spec,
        latest,
        delta1hPct,
        isFlashing,
      };
    });
  }, [candles, latestCandleTick]);

  const kpis = useMemo(() => {
    const totals = computeCurrencyIsolatedTotals(snapshots);
    const benchmarks = computeVenueBenchmarks(orders, executions, snapshots);

    const totalFills24h = executions.length;
    const validLatencies = benchmarks
      .map((b) => b.avgLifecycleMs)
      .filter((ms): ms is number => ms !== null);
    const avgLifecycleMs =
      validLatencies.length > 0
        ? validLatencies.reduce((acc, v) => acc + v, 0) / validLatencies.length
        : null;

    const onlineCount = VENUES.filter((v) => {
      const hb = resolveVenueHeartbeat(heartbeats, v.id);
      return classifyHeartbeatFreshness(hb) === "live";
    }).length;

    return {
      usdBook: totals.usdBook,
      usdtBooksCombined: totals.usdtBooksCombined,
      totalFills24h,
      avgLifecycleMs,
      onlineCount,
    };
  }, [snapshots, orders, executions, heartbeats]);

  return (
    <section
      aria-label="Live market tickers and isolated portfolio KPIs"
      className="space-y-3"
    >
      {/* Market Tickers */}
      <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
        {tickerItems.map((item) => {
          const isUp = (item.delta1hPct ?? 0) >= 0;
          return (
            <div
              key={`${item.id}-${item.latest?.timeSec ?? "empty"}`}
              className={cn(
                "panel-surface flex items-center justify-between rounded-xl px-3.5 py-2.5",
                item.isFlashing &&
                  (isUp ? "animate-flash-buy" : "animate-flash-sell"),
              )}
            >
              <div className="min-w-0">
                <div className="text-[11px] font-medium tracking-wide text-[#8B95A5]">
                  {item.label}
                </div>
                <div className="mt-0.5 text-sm font-semibold text-[#F1F5F9] tabular-nums-mono">
                  {item.latest
                    ? formatPrice(item.latest.close, item.currency)
                    : "—"}
                </div>
              </div>
              <span
                className={cn(
                  "rounded-md px-2 py-0.5 text-xs font-medium tabular-nums-mono",
                  item.delta1hPct === null
                    ? "bg-white/[0.04] text-[#8B95A5]"
                    : isUp
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-rose-500/15 text-rose-300",
                )}
              >
                {formatSignedPct(item.delta1hPct)}
              </span>
            </div>
          );
        })}
      </div>

      {/* Strictly Currency-Isolated KPI Strip */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
        <div className="panel-surface rounded-xl px-3.5 py-2.5">
          <div className="flex items-center justify-between text-[11px] text-[#8B95A5]">
            <span>USD Book Equity</span>
            <span className="rounded bg-yellow-400/15 px-1.5 py-0.5 text-[10px] font-medium text-yellow-300">
              ALPACA · USD
            </span>
          </div>
          <div className="mt-1 text-base font-semibold text-[#F1F5F9] tabular-nums-mono">
            {kpis.usdBook ? formatCurrency(kpis.usdBook.equity, "USD") : "—"}
          </div>
        </div>

        <div className="panel-surface rounded-xl px-3.5 py-2.5">
          <div className="flex items-center justify-between text-[11px] text-[#8B95A5]">
            <span>USDT Books Combined</span>
            <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-medium text-cyan-300">
              3 CEX · USDT
            </span>
          </div>
          <div className="mt-1 text-base font-semibold text-[#F1F5F9] tabular-nums-mono">
            {kpis.usdtBooksCombined
              ? formatCurrency(kpis.usdtBooksCombined.equity, "USDT")
              : "—"}
          </div>
        </div>

        <div className="panel-surface rounded-xl px-3.5 py-2.5">
          <div className="text-[11px] text-[#8B95A5]">24h Live Fills</div>
          <div className="mt-1 text-base font-semibold text-[#F1F5F9] tabular-nums-mono">
            {kpis.totalFills24h.toLocaleString("en-US")}
          </div>
        </div>

        <div className="panel-surface rounded-xl px-3.5 py-2.5">
          <div className="text-[11px] text-[#8B95A5]">Avg Order Lifecycle</div>
          <div className="mt-1 text-base font-semibold text-[#F1F5F9] tabular-nums-mono">
            {formatLatencyMs(kpis.avgLifecycleMs)}
          </div>
        </div>

        <div className="panel-surface col-span-2 rounded-xl px-3.5 py-2.5 sm:col-span-1">
          <div className="text-[11px] text-[#8B95A5]">
            Active Sandbox Venues
          </div>
          <div className="mt-1 flex items-center gap-2 text-base font-semibold text-[#F1F5F9] tabular-nums-mono">
            <span>{kpis.onlineCount} / 4 Online</span>
          </div>
        </div>
      </div>
    </section>
  );
}
