"use client";

import dynamic from "next/dynamic";
import { startTransition, useEffect, useMemo, useState } from "react";
import { ArrowRight, GitFork, Pause, Play, Star } from "lucide-react";
import {
  BaturLogoMark,
  ExchangeLogo,
  GitHubMark,
} from "@/components/showcase/BrandMarks";
import { MiniCandlestickPreview } from "@/components/showcase/MiniCandlestickPreview";
import { useLiveShowcaseFeed } from "@/hooks/useLiveShowcaseFeed";
import { cn } from "@/lib/format";
import type { GitHubRepoStats } from "@/lib/github";
import {
  buildShowcaseOrderFeed,
  extractMiniCandles,
  resolveHeroCandlesForExchange,
  SHOWCASE_EXCHANGE_BY_ID,
  SHOWCASE_EXCHANGES,
  type ShowcaseAgentOrder,
  type ShowcaseExchangeId,
} from "@/lib/showcase-data";
import type { InitialShowcaseState } from "@/types/showcase";

function HeroSceneSkeleton() {
  return (
    <div
      className="flex h-full w-full min-h-[340px] items-center justify-center"
      aria-busy="true"
    >
      <span className="text-xs tracking-wide text-[#8B949E]">
        Initializing 3D isometric market canvas…
      </span>
    </div>
  );
}

const IsometricCandleScene = dynamic(
  () =>
    import("@/components/showcase/IsometricCandleScene").then(
      (mod) => mod.IsometricCandleScene,
    ),
  {
    ssr: false,
    loading: () => <HeroSceneSkeleton />,
  },
);

interface ShowcaseDashboardProps {
  initialData: InitialShowcaseState;
  github: GitHubRepoStats;
}

const STREAM_MINUTE_OFFSETS = [1, 3, 5, 7, 9, 12, 14, 17, 20, 23] as const;

const ROTATING_SIMULATED_FILLS: readonly Omit<
  ShowcaseAgentOrder,
  "id" | "timeLabel"
>[] = [
  { agent: "Agent-02", exchange: "binance", side: "BUY", amountLabel: "0.38 BTC" },
  { agent: "Agent-05", exchange: "okx", side: "BUY", amountLabel: "6.4 ETH" },
  { agent: "Agent-04", exchange: "bybit", side: "SELL", amountLabel: "95 SOL" },
  { agent: "Agent-01", exchange: "coinbase", side: "BUY", amountLabel: "0.24 BTC" },
  { agent: "Agent-08", exchange: "dydx", side: "BUY", amountLabel: "18,500 ARB" },
  { agent: "Agent-07", exchange: "kraken", side: "SELL", amountLabel: "640 LINK" },
  { agent: "Agent-03", exchange: "binance", side: "BUY", amountLabel: "42 BNB" },
  { agent: "Agent-09", exchange: "bybit", side: "BUY", amountLabel: "320 AVAX" },
];

function formatUtcHHMM(ms: number): string {
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return "--:--";
  return date.toISOString().slice(11, 16);
}

function hydrateSeedOrderTimestamps(
  orders: ShowcaseAgentOrder[],
  anchorIso: string,
): ShowcaseAgentOrder[] {
  const anchorMs = Date.parse(anchorIso);
  if (!Number.isFinite(anchorMs)) return orders;
  return orders.map((order, idx) => {
    if (order.isLive) return order;
    const offsetMin = STREAM_MINUTE_OFFSETS[idx] ?? (idx + 1) * 2;
    return {
      ...order,
      timeLabel: formatUtcHHMM(anchorMs - offsetMin * 60_000),
    };
  });
}

export function ShowcaseDashboard({
  initialData,
  github,
}: ShowcaseDashboardProps) {
  const [selectedExchangeId, setSelectedExchangeId] =
    useState<ShowcaseExchangeId>("binance");
  const [streamPaused, setStreamPaused] = useState(false);
  const [simulatedOrders, setSimulatedOrders] = useState<ShowcaseAgentOrder[]>(
    [],
  );
  const [newestOrderId, setNewestOrderId] = useState<string | null>(null);

  const feed = useLiveShowcaseFeed({ initialData });

  const selectedExchange = SHOWCASE_EXCHANGE_BY_ID[selectedExchangeId];

  const heroCandlesByExchange = useMemo(() => {
    const record = {} as Record<
      ShowcaseExchangeId,
      ReturnType<typeof resolveHeroCandlesForExchange>
    >;
    for (const ex of SHOWCASE_EXCHANGES) {
      record[ex.id] = resolveHeroCandlesForExchange(ex.id, feed.candles);
    }
    return record;
  }, [feed.candles]);

  const activeCandles = heroCandlesByExchange[selectedExchangeId];

  // Calm chronological stream tick so the showcase feels genuinely alive while respecting reduced motion and pause
  useEffect(() => {
    if (streamPaused) return;
    if (typeof window === "undefined") return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    let step = 0;
    const timer = window.setInterval(() => {
      const template =
        ROTATING_SIMULATED_FILLS[step % ROTATING_SIMULATED_FILLS.length];
      step += 1;
      const id = `tick-${Date.now()}-${step}`;
      const nextOrder: ShowcaseAgentOrder = {
        id,
        timeLabel: formatUtcHHMM(Date.now()),
        ...template,
      };
      setNewestOrderId(id);
      setSimulatedOrders((prev) => [nextOrder, ...prev].slice(0, 10));
    }, 16_000);

    return () => window.clearInterval(timer);
  }, [streamPaused]);

  const baseFeedOrders = useMemo(() => {
    const merged = buildShowcaseOrderFeed(feed.executions, 10);
    return hydrateSeedOrderTimestamps(merged, initialData.loadedAt);
  }, [feed.executions, initialData.loadedAt]);

  const visibleOrders = useMemo(() => {
    const combined = [...simulatedOrders, ...baseFeedOrders];
    const seen = new Set<string>();
    const deduped: ShowcaseAgentOrder[] = [];
    for (const item of combined) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      deduped.push(item);
      if (deduped.length >= 10) break;
    }
    return deduped;
  }, [simulatedOrders, baseFeedOrders]);

  const handleSelectExchange = (id: ShowcaseExchangeId) => {
    startTransition(() => {
      setSelectedExchangeId(id);
    });
  };

  return (
    <div className="showcase-canvas flex min-h-dvh flex-col bg-[#11141A] text-[#F0F6FC] xl:h-dvh xl:overflow-hidden">
      <div className="mx-auto flex w-full max-w-[1520px] flex-1 flex-col gap-4 px-4 py-4 sm:px-6 sm:py-5 lg:gap-5 xl:min-h-0">
        {/* 1. Top Header Bar (3-part horizontal layout) */}
        <header className="grid shrink-0 grid-cols-1 items-center gap-3 md:grid-cols-[auto_1fr_auto] lg:gap-6">
          {/* Left: 3D Geometric Cube Emblem + Title & Subtitle */}
          <div className="flex items-center gap-3">
            <BaturLogoMark className="h-10 w-10 shrink-0" />
            <div>
              <h1 className="text-[20px] font-bold uppercase leading-none tracking-[0.04em] text-[#F0F6FC] sm:text-[22px]">
                BATUR TRADER
              </h1>
              <p className="mt-1 text-[12px] leading-none text-[#8B949E]">
                Autonomous Multi-Agent Quant Portfolio
              </p>
            </div>
          </div>

          {/* Center: Compact Rounded GitHub Showcase Pill */}
          <div className="flex justify-start md:justify-center">
            <div className="inline-flex max-w-full flex-wrap items-center gap-3 rounded-xl border border-white/[0.08] bg-[#181D25] px-3.5 py-2 sm:flex-nowrap sm:gap-4">
              <div className="flex items-center gap-2.5 min-w-0">
                <GitHubMark className="h-7 w-7 shrink-0 text-[#F0F6FC]" />
                <div className="min-w-0">
                  <div className="truncate text-[12.5px] font-medium leading-tight text-[#F0F6FC]">
                    {github.displayUrl}
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-[10.5px] text-[#8B949E]">
                    <span className="inline-flex items-center gap-1 rounded border border-white/[0.06] bg-white/[0.03] px-1.5 py-[1px] tabular-nums-mono">
                      <Star
                        className="h-2.5 w-2.5 text-[#8B949E]"
                        aria-hidden="true"
                      />
                      <span>{github.stars} Stars</span>
                    </span>
                    <span className="inline-flex items-center gap-1 rounded border border-white/[0.06] bg-white/[0.03] px-1.5 py-[1px] tabular-nums-mono">
                      <GitFork
                        className="h-2.5 w-2.5 text-[#8B949E]"
                        aria-hidden="true"
                      />
                      <span>Fork {github.forks}</span>
                    </span>
                  </div>
                </div>
              </div>

              <a
                href={github.href}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-white/[0.09] bg-[#222834] px-3 py-1.5 text-[12px] font-medium text-[#F0F6FC] transition-colors hover:border-white/[0.18] hover:bg-[#2A3241]"
              >
                <span>View on GitHub</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            </div>
          </div>

          {/* Right: Subtle Live Status Pill */}
          <div className="flex justify-start md:justify-end">
            <div className="inline-flex items-center gap-2.5 rounded-xl border border-white/[0.08] bg-[#181D25] px-3.5 py-2.5 text-[12.5px]">
              <span
                className="live-dot-matte h-2 w-2 shrink-0 rounded-full bg-[#34B37B]"
                aria-hidden="true"
              />
              <span className="font-medium text-[#D1D8E0]">
                9 Agents Active
              </span>
              <span className="text-[#596270]" aria-hidden="true">
                •
              </span>
              <span className="text-[#8B949E]">Live Execution Engine</span>
            </div>
          </div>
        </header>

        {/* Main 2-Column Showcase Body (~72% Left Hero + Bottom Strip | ~28% Right Order Stream) */}
        <main className="grid flex-1 grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_308px] xl:min-h-0 xl:grid-cols-[minmax(0,1fr)_336px]">
          {/* Left Column: 3D Hero Centerpiece + 6 Connected Exchanges Strip */}
          <div className="flex min-h-0 flex-col justify-between gap-4">
            {/* 2. Main Hero Centerpiece: 3D Isometric Candlestick Chart */}
            <section
              aria-label="3D Isometric Candlestick Chart"
              className="relative flex-1 min-h-[360px] lg:min-h-[420px] xl:min-h-0"
            >
              <IsometricCandleScene
                exchange={selectedExchange}
                candles={activeCandles}
              />
            </section>

            {/* 4. Bottom Strip: CONNECTED EXCHANGES (6 equal-width rounded cards) */}
            <section aria-labelledby="connected-exchanges-heading" className="shrink-0">
              <div className="mb-2.5 flex items-center justify-between">
                <h2
                  id="connected-exchanges-heading"
                  className="text-[12px] font-semibold uppercase tracking-[0.06em] text-[#E6EDF3]"
                >
                  CONNECTED EXCHANGES
                </h2>
                <span className="text-[11px] text-[#8B949E]">
                  Viewing{" "}
                  <span className="font-medium text-[#D1D8E0]">
                    {selectedExchange.name}
                  </span>{" "}
                  · {selectedExchange.symbol}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                {SHOWCASE_EXCHANGES.map((ex) => {
                  const isSelected = ex.id === selectedExchangeId;
                  const miniCandles = extractMiniCandles(
                    heroCandlesByExchange[ex.id],
                  );

                  return (
                    <button
                      key={ex.id}
                      type="button"
                      onClick={() => handleSelectExchange(ex.id)}
                      aria-pressed={isSelected}
                      className={cn(
                        "group flex flex-col justify-between rounded-xl border p-3 text-left transition-colors",
                        isSelected
                          ? "border-white/[0.26] bg-[#1D232E]"
                          : "border-white/[0.08] bg-[#181D25] hover:border-white/[0.16] hover:bg-[#1B212B]",
                      )}
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <ExchangeLogo exchange={ex.id} size="md" />
                        <div className="min-w-0">
                          <div className="truncate text-[12px] font-semibold tracking-[0.03em] text-[#F0F6FC]">
                            {ex.name}
                          </div>
                          <div className="truncate text-[10.5px] leading-tight text-[#8B949E]">
                            {ex.pairLabel}
                          </div>
                        </div>
                      </div>

                      <div className="mt-2.5">
                        <MiniCandlestickPreview candles={miniCandles} />
                      </div>
                    </button>
                  );
                })}
              </div>
            </section>
          </div>

          {/* 3. Right Sidebar Panel (~28% width): LAST 10 AGENT ORDERS */}
          <aside
            aria-labelledby="last-orders-heading"
            className="flex min-h-0 flex-col rounded-2xl border border-white/[0.08] bg-[#181D25] px-4 py-4 sm:px-5"
          >
            <div className="flex items-start justify-between gap-2 pb-3 border-b border-white/[0.07]">
              <div>
                <h2
                  id="last-orders-heading"
                  className="text-[13.5px] font-semibold uppercase tracking-[0.04em] text-[#F0F6FC]"
                >
                  LAST 10 AGENT ORDERS
                </h2>
                <p className="mt-0.5 text-[11.5px] text-[#8B949E]">
                  Live Stream
                </p>
              </div>

              <button
                type="button"
                onClick={() => setStreamPaused((prev) => !prev)}
                aria-label={
                  streamPaused
                    ? "Resume live order stream"
                    : "Pause live order stream"
                }
                className="inline-flex h-6 w-6 items-center justify-center rounded-md border border-white/[0.06] bg-transparent text-[#6E7681] transition-colors hover:border-white/[0.14] hover:bg-white/[0.04] hover:text-[#D1D8E0]"
              >
                {streamPaused ? (
                  <Play className="h-3 w-3" aria-hidden="true" />
                ) : (
                  <Pause className="h-3 w-3" aria-hidden="true" />
                )}
              </button>
            </div>

            <ol className="flex flex-1 flex-col justify-between divide-y divide-white/[0.06] overflow-y-auto">
              {visibleOrders.map((order) => {
                const isBuy = order.side === "BUY";
                const exMeta = SHOWCASE_EXCHANGE_BY_ID[order.exchange];
                const isNewest = order.id === newestOrderId;

                return (
                  <li
                    key={order.id}
                    className={cn(
                      "flex flex-1 items-center",
                      isNewest && "order-row-enter",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => handleSelectExchange(order.exchange)}
                      className="group -mx-1.5 w-[calc(100%+0.75rem)] rounded-md px-1.5 py-1.5 text-left transition-colors hover:bg-white/[0.03]"
                    >
                      {/* Line 1: HH:MM • Agent-XX • [Exchange Logo] EXCHANGE */}
                      <div className="flex items-center gap-1.5 text-[12px] leading-tight">
                        <span className="tabular-nums-mono font-medium text-[#E6EDF3]">
                          {order.timeLabel}
                        </span>
                        <span className="text-[#596270]" aria-hidden="true">
                          •
                        </span>
                        <span className="font-medium text-[#E6EDF3]">
                          {order.agent}
                        </span>
                        <span className="text-[#596270]" aria-hidden="true">
                          •
                        </span>
                        <span className="inline-flex items-center gap-1 min-w-0">
                          <ExchangeLogo exchange={order.exchange} size="sm" />
                          <span className="truncate text-[11.5px] font-semibold tracking-[0.03em] text-[#E6EDF3]">
                            {exMeta.name}
                          </span>
                        </span>
                      </div>

                      {/* Line 2: Small muted-tint pill (Bought/Sold) + simple amount */}
                      <div className="mt-1 flex items-center gap-2">
                        <span
                          className={cn(
                            "inline-flex items-center rounded px-1.5 py-[1px] text-[10.5px] font-medium leading-snug",
                            isBuy
                              ? "border border-[#34B37B]/20 bg-[#34B37B]/14 text-[#34B37B]"
                              : "border border-[#DF4A52]/20 bg-[#DF4A52]/14 text-[#DF4A52]",
                          )}
                        >
                          {isBuy ? "Bought" : "Sold"}
                        </span>
                        <span className="tabular-nums-mono text-[11.5px] text-[#9AA5B4]">
                          {order.amountLabel}
                        </span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ol>
          </aside>
        </main>
      </div>
    </div>
  );
}
