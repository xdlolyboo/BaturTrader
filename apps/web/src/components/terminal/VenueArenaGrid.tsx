"use client";

import { ArrowUpRight, Wallet } from "lucide-react";
import {
  classifyHeartbeatFreshness,
  cn,
  formatCurrency,
  getLatestSnapshotsByVenue,
  parseDecimal,
  resolveVenueHeartbeat,
} from "@/lib/format";
import { VENUES } from "@/lib/venues";
import type {
  ShowcaseExecution,
  ShowcaseHeartbeat,
  ShowcaseOrder,
  ShowcaseSnapshot,
  VenueId,
} from "@/types/showcase";

interface VenueArenaGridProps {
  selectedVenue: VenueId;
  onSelectVenue: (venue: VenueId) => void;
  snapshots: ShowcaseSnapshot[];
  orders: ShowcaseOrder[];
  executions: ShowcaseExecution[];
  heartbeats: ShowcaseHeartbeat[];
}

export function VenueArenaGrid({
  selectedVenue,
  onSelectVenue,
  snapshots,
  executions,
  heartbeats,
}: VenueArenaGridProps) {
  const latestSnapshots = getLatestSnapshotsByVenue(snapshots);

  return (
    <section aria-label="Active trading exchanges">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {VENUES.map((venue) => {
          const isSelected = selectedVenue === venue.id;
          const snap = latestSnapshots[venue.id];
          const hb = resolveVenueHeartbeat(heartbeats, venue.id);
          const freshness = classifyHeartbeatFreshness(hb);
          const equityNum = parseDecimal(snap?.equity);
          const fillsCount = executions.filter(
            (e) => e.venue === venue.id,
          ).length;

          const isZeroBalance = equityNum !== null && equityNum <= 0;

          const statusPill =
            freshness === "paused"
              ? {
                  text: "Paused",
                  cls: "bg-amber-100 text-amber-800",
                }
              : freshness === "killed"
                ? {
                    text: "Stopped",
                    cls: "bg-rose-100 text-rose-700",
                  }
                : freshness === "offline"
                  ? {
                      text: "Offline",
                      cls: "bg-rose-50 text-rose-700",
                    }
                  : isZeroBalance
                    ? {
                        text: "Awaiting funds",
                        cls: "bg-slate-100 text-slate-600",
                      }
                    : fillsCount > 0
                      ? {
                          text: `${fillsCount} ${fillsCount === 1 ? "trade" : "trades"}`,
                          cls: "bg-[#111318] text-white",
                        }
                      : freshness === "live"
                        ? {
                            text: "Live",
                            cls: "bg-[#DCFCE7] text-[#15803D]",
                          }
                        : {
                            text: "Standby",
                            cls: "bg-slate-100 text-slate-600",
                          };

          const formattedBalance = snap
            ? formatCurrency(snap.equity, venue.quoteCurrency, {
                showSuffix: false,
              })
            : "—";

          return (
            <button
              key={venue.id}
              type="button"
              onClick={() => onSelectVenue(venue.id)}
              aria-pressed={isSelected}
              className={cn(
                "panel-surface-interactive group relative flex flex-col justify-between rounded-[24px] p-5 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111318]",
                isSelected && "ring-2 ring-[#111318]/15 border-[#111318]/20",
              )}
            >
              {/* Top Row: Friendly Exchange Name + Jet-Black Circular Badge */}
              <div className="flex w-full items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span
                      className="inline-block h-2 w-2 rounded-full shrink-0"
                      style={{ backgroundColor: venue.chartStrokeHex }}
                      aria-hidden="true"
                    />
                    <span className="text-sm font-medium text-[#525866]">
                      {venue.displayName}
                    </span>
                    <span className="text-[11px] font-medium text-[#9CA3AF]">
                      {venue.quoteCurrency}
                    </span>
                  </div>
                </div>

                <span className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#111318] text-white shadow-xs transition-transform group-hover:scale-105">
                  <Wallet className="h-4 w-4" aria-hidden="true" />
                  <span
                    className={cn(
                      "absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-white",
                      freshness === "live"
                        ? "bg-emerald-500"
                        : freshness === "paused" || freshness === "stale"
                          ? "bg-amber-400"
                          : freshness === "offline" || freshness === "killed"
                            ? "bg-rose-400"
                            : "bg-slate-300",
                    )}
                    aria-hidden="true"
                  />
                </span>
              </div>

              {/* Center Metric: Simulated Account Balance + Compact Pill */}
              <div className="mt-4 flex flex-wrap items-baseline gap-2">
                <span className="text-2xl font-semibold tracking-tight text-[#111318] tabular-nums-sans">
                  {formattedBalance}
                </span>
                {venue.quoteCurrency === "USDT" && snap ? (
                  <span className="text-xs font-medium text-[#7C8496]">
                    USDT
                  </span>
                ) : null}
                <span
                  className={cn(
                    "inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-medium",
                    statusPill.cls,
                  )}
                >
                  {statusPill.text}
                </span>
              </div>

              {/* Quiet Footer */}
              <div className="mt-4 flex w-full items-center justify-between text-xs text-[#7C8496]">
                <span>{venue.accountType} · BTC &amp; ETH</span>
                <span className="inline-flex items-center gap-0.5 font-medium text-[#111318] opacity-65 transition-opacity group-hover:opacity-100">
                  <span>Chart</span>
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
