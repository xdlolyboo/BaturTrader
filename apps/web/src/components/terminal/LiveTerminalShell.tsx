"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowRight, ShieldCheck } from "lucide-react";
import { TelemetryHeader } from "@/components/layout/TelemetryHeader";
import { ExchangeChartGrid } from "@/components/terminal/ExchangeChartGrid";
import { LiveTradeTape } from "@/components/terminal/LiveTradeTape";
import { VenueArenaGrid } from "@/components/terminal/VenueArenaGrid";
import { useLiveShowcaseFeed } from "@/hooks/useLiveShowcaseFeed";
import {
  classifyHeartbeatFreshness,
  cn,
  formatCurrency,
  getLatestSnapshotsByVenue,
  resolveVenueHeartbeat,
} from "@/lib/format";
import { VENUES } from "@/lib/venues";
import type { InitialShowcaseState, VenueId } from "@/types/showcase";

interface LiveTerminalShellProps {
  initialData: InitialShowcaseState;
}

export function LiveTerminalShell({ initialData }: LiveTerminalShellProps) {
  const [selectedVenue, setSelectedVenue] = useState<VenueId>("alpaca_paper");

  const feed = useLiveShowcaseFeed({ initialData });
  const latestSnapshots = getLatestSnapshotsByVenue(feed.snapshots);

  const handleSelectVenue = (venue: VenueId) => {
    setSelectedVenue(venue);
    const el = document.getElementById(`chart-${venue}`);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  const standbyTapeReason = initialData.configured
    ? "Agents are watching the markets"
    : "Demo Mode · Waiting for feed";

  return (
    <div className="min-h-screen flex flex-col">
      <TelemetryHeader
        heartbeats={feed.heartbeats}
        realtimeStatus={feed.status}
        activeRoute="terminal"
      />

      <main className="mx-auto w-full max-w-[1320px] flex-1 space-y-7 px-4 pb-12 pt-3 sm:px-6">
        {/* Clean Friendly Hero Row (mirrors "Hello, James!" + soft white right pill) */}
        <section
          aria-label="Welcome to BaturTrade"
          className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end"
        >
          <div>
            <h1 className="text-3xl font-semibold tracking-tight text-[#111318] sm:text-[34px]">
              Watch BaturTrade Live
            </h1>
            <p className="mt-1.5 max-w-2xl text-sm text-[#6B7280]">
              Automated crypto agents trading simulated demo accounts across
              four exchanges in real time.
            </p>
          </div>

          <div className="inline-flex w-fit items-center gap-2 rounded-full border border-black/[0.06] bg-white/95 px-4 py-2 text-xs font-medium text-[#374151] shadow-[0_6px_20px_-10px_rgba(15,23,42,0.16)]">
            <ShieldCheck
              className="h-4 w-4 text-emerald-600"
              aria-hidden="true"
            />
            <span>Simulated Funds · Public Read-Only</span>
          </div>
        </section>

        {/* Row 1: 4 Soft White Exchange Balance Cards */}
        <VenueArenaGrid
          selectedVenue={selectedVenue}
          onSelectVenue={handleSelectVenue}
          snapshots={feed.snapshots}
          orders={feed.orders}
          executions={feed.executions}
          heartbeats={feed.heartbeats}
        />

        {/* Row 2: Dedicated Live Chart For Every Exchange (2x2 Grid) */}
        <ExchangeChartGrid
          candles={feed.candles}
          executions={feed.executions}
          heartbeats={feed.heartbeats}
          highlightedVenue={selectedVenue}
        />

        {/* Row 3: Two-Column Summary (Exchanges List + Recent Agent Trades) */}
        <section
          aria-label="Exchanges overview and recent trades"
          className="grid grid-cols-1 gap-5 lg:grid-cols-12"
        >
          {/* Left: Active Exchanges List (mirrors "Eventos" card in reference) */}
          <div className="panel-surface flex flex-col justify-between rounded-[24px] p-5 sm:p-6 lg:col-span-7">
            <div>
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold tracking-tight text-[#111318]">
                    Exchanges
                  </h2>
                  <p className="mt-0.5 text-xs text-[#7C8496]">
                    Paper &amp; demo accounts currently monitored by trading
                    agents
                  </p>
                </div>
                <Link
                  href="/architecture"
                  className="inline-flex items-center gap-1 rounded-full bg-[#F3F4F8] px-3 py-1.5 text-xs font-medium text-[#111318] transition-colors hover:bg-[#111318] hover:text-white"
                >
                  <span>How it works</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>

              <div className="mt-4 divide-y divide-black/[0.05]">
                {VENUES.map((venue) => {
                  const snap = latestSnapshots[venue.id];
                  const hb = resolveVenueHeartbeat(feed.heartbeats, venue.id);
                  const freshness = classifyHeartbeatFreshness(hb);
                  const tradesCount = feed.executions.filter(
                    (e) => e.venue === venue.id,
                  ).length;

                  const badge =
                    freshness === "live"
                      ? { label: "Active", cls: "bg-[#DCFCE7] text-[#15803D]" }
                      : freshness === "paused"
                        ? {
                            label: "Paused",
                            cls: "bg-amber-100 text-amber-800",
                          }
                        : freshness === "killed"
                          ? {
                              label: "Stopped",
                              cls: "bg-rose-100 text-rose-700",
                            }
                          : freshness === "offline"
                            ? {
                                label: "Offline",
                                cls: "bg-rose-50 text-rose-700",
                              }
                            : {
                                label: "Standby",
                                cls: "bg-slate-100 text-slate-600",
                              };

                  return (
                    <Link
                      key={venue.id}
                      href={`/venues/${venue.id}`}
                      className="group flex flex-wrap items-center justify-between gap-3 py-3.5 transition-colors hover:bg-[#F8F9FC] -mx-2 px-2 rounded-2xl"
                    >
                      <div className="flex items-center gap-3 min-w-[160px]">
                        <span
                          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white"
                          style={{ backgroundColor: venue.chartStrokeHex }}
                          aria-hidden="true"
                        >
                          {venue.displayName.slice(0, 2).toUpperCase()}
                        </span>
                        <div>
                          <div className="text-sm font-semibold text-[#111318]">
                            {venue.displayName}
                          </div>
                          <div className="text-xs text-[#7C8496]">
                            {venue.symbols.join(" · ")}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center gap-4 sm:gap-6 ml-auto">
                        <span
                          className={cn(
                            "inline-flex items-center rounded-full px-3 py-1 text-xs font-medium",
                            badge.cls,
                          )}
                        >
                          {badge.label}
                        </span>

                        <span className="hidden sm:inline-block text-xs text-[#7C8496] tabular-nums-sans">
                          {tradesCount}{" "}
                          {tradesCount === 1 ? "trade" : "trades"}
                        </span>

                        <span className="min-w-[112px] text-right text-sm font-semibold text-[#111318] tabular-nums-sans">
                          {snap
                            ? formatCurrency(snap.equity, venue.quoteCurrency, {
                                showSuffix: venue.quoteCurrency === "USDT",
                              })
                            : "—"}
                        </span>

                        <ArrowRight
                          className="h-4 w-4 text-[#9CA3AF] transition-transform group-hover:translate-x-0.5 group-hover:text-[#111318]"
                          aria-hidden="true"
                        />
                      </div>
                    </Link>
                  );
                })}
              </div>
            </div>

            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-black/[0.05] pt-3.5 text-xs text-[#7C8496]">
              <span>
                USD (Alpaca) and USDT (Binance, Bybit, OKX) balances are always
                tracked separately.
              </span>
            </div>
          </div>

          {/* Right: Recent Trades (mirrors "Ventas" card in reference) */}
          <div className="lg:col-span-5">
            <LiveTradeTape
              items={feed.tapeItems}
              newestTapeId={feed.newestTapeId}
              isLiveStream={feed.status === "live"}
              standbyReason={standbyTapeReason}
            />
          </div>
        </section>
      </main>

      <footer className="py-6">
        <div className="mx-auto flex max-w-[1320px] flex-wrap items-center justify-between gap-2 px-4 text-xs text-[#7C8496] sm:px-6">
          <span>
            BaturTrade · Public Paper-Trading Showcase (Simulated Capital Only)
          </span>
          <span>Live data streams automatically · No login required</span>
        </div>
      </footer>
    </div>
  );
}
