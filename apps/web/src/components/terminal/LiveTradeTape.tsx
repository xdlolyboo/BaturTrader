"use client";

import { startTransition, useMemo, useState } from "react";
import { ArrowDownRight, ArrowUpRight, Pause, Play, Sparkles } from "lucide-react";
import {
  cn,
  formatPrice,
  formatQty,
  formatRelativeAge,
} from "@/lib/format";
import { VENUES, VENUE_BY_ID } from "@/lib/venues";
import type { ShowcaseTapeItem, VenueId } from "@/types/showcase";

interface LiveTradeTapeProps {
  items: ShowcaseTapeItem[];
  newestTapeId: string | null;
  isLiveStream: boolean;
  standbyReason?: string;
}

type FilterOption = "ALL" | VenueId;

export function LiveTradeTape({
  items,
  newestTapeId,
  isLiveStream,
  standbyReason = "Agents are watching the markets",
}: LiveTradeTapeProps) {
  const [venueFilter, setVenueFilter] = useState<FilterOption>("ALL");
  const [pausedScroll, setPausedScroll] = useState<boolean>(false);
  const [frozenItems, setFrozenItems] = useState<ShowcaseTapeItem[] | null>(
    null,
  );

  const displayedItems = useMemo(() => {
    const source = pausedScroll && frozenItems ? frozenItems : items;
    if (venueFilter === "ALL") return source;
    return source.filter((item) => item.venue === venueFilter);
  }, [items, frozenItems, pausedScroll, venueFilter]);

  const handleTogglePause = () => {
    if (!pausedScroll) {
      setFrozenItems(items);
      setPausedScroll(true);
    } else {
      setFrozenItems(null);
      setPausedScroll(false);
    }
  };

  return (
    <aside
      aria-label="Recent agent trades"
      className="panel-surface flex min-h-[360px] max-h-[460px] flex-col rounded-[24px] p-5 sm:p-6"
    >
      {/* Header matching the reference "Ventas" card */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-base font-semibold tracking-tight text-[#111318]">
            Recent Trades
          </h2>
          <span
            className={cn(
              "inline-flex h-2 w-2 rounded-full",
              isLiveStream ? "bg-emerald-500" : "bg-amber-400",
            )}
            aria-hidden="true"
          />
        </div>

        <button
          type="button"
          onClick={handleTogglePause}
          aria-pressed={pausedScroll}
          className={cn(
            "inline-flex items-center gap-1 rounded-full border px-3 py-1 text-[11px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111318]",
            pausedScroll
              ? "border-amber-200 bg-amber-50 text-amber-800"
              : "border-black/[0.06] bg-[#F7F8FC] text-[#525866] hover:text-[#111318]",
          )}
        >
          {pausedScroll ? (
            <>
              <Play className="h-3 w-3" aria-hidden="true" />
              <span>Resume</span>
            </>
          ) : (
            <>
              <Pause className="h-3 w-3" aria-hidden="true" />
              <span>Pause</span>
            </>
          )}
        </button>
      </div>

      {/* Soft Filter Pills */}
      <div className="mt-3 flex items-center gap-1.5 overflow-x-auto pb-1">
        <button
          type="button"
          onClick={() => startTransition(() => setVenueFilter("ALL"))}
          className={cn(
            "rounded-full px-3 py-1 text-xs font-medium transition-colors",
            venueFilter === "ALL"
              ? "bg-[#111318] text-white"
              : "bg-[#F3F4F8] text-[#6B7280] hover:text-[#111318]",
          )}
        >
          All
        </button>
        {VENUES.map((v) => (
          <button
            key={v.id}
            type="button"
            onClick={() => startTransition(() => setVenueFilter(v.id))}
            className={cn(
              "rounded-full px-3 py-1 text-xs font-medium transition-colors whitespace-nowrap",
              venueFilter === v.id
                ? "bg-[#111318] text-white"
                : "bg-[#F3F4F8] text-[#6B7280] hover:text-[#111318]",
            )}
          >
            {v.displayName}
          </button>
        ))}
      </div>

      {/* Activity Feed */}
      <div className="mt-3 flex-1 overflow-y-auto divide-y divide-black/[0.05]">
        {displayedItems.length === 0 ? (
          <div className="flex h-full min-h-[210px] flex-col items-center justify-center gap-2 rounded-2xl bg-[#F8F9FC] px-6 text-center">
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-white text-[#111318] shadow-xs">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </span>
            <p className="text-sm font-medium text-[#111318]">
              {standbyReason}
            </p>
            <p className="max-w-[260px] text-xs leading-relaxed text-[#7C8496]">
              Every buy or sell order placed by the trading agents streams here
              automatically in real time.
            </p>
          </div>
        ) : (
          displayedItems.map((item) => {
            const venueMeta = VENUE_BY_ID[item.venue];
            const isBuy = item.side === "BUY";
            const isNewest = !pausedScroll && newestTapeId === item.id;
            const statusUpper = item.status.toUpperCase();
            const isRejected = statusUpper === "REJECTED";

            return (
              <div
                key={item.id}
                className={cn(
                  "tape-row flex items-center justify-between gap-3 py-3",
                  isNewest &&
                    (isBuy ? "animate-flash-buy" : "animate-flash-sell"),
                )}
              >
                {/* Left: Soft Circular Action Icon + Description */}
                <div className="flex min-w-0 items-center gap-3">
                  <span
                    className={cn(
                      "flex h-9 w-9 shrink-0 items-center justify-center rounded-full",
                      isBuy
                        ? "bg-[#DCFCE7] text-[#15803D]"
                        : "bg-[#FFE4E6] text-[#BE123C]",
                    )}
                    aria-hidden="true"
                  >
                    {isBuy ? (
                      <ArrowUpRight className="h-4 w-4" />
                    ) : (
                      <ArrowDownRight className="h-4 w-4" />
                    )}
                  </span>

                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium text-[#111318]">
                      {isBuy ? "Buy" : "Sell"} {item.symbol || "Crypto"}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-xs text-[#7C8496]">
                      <span>{venueMeta?.displayName ?? item.venue}</span>
                      <span>·</span>
                      <span>{formatRelativeAge(item.ts)}</span>
                      {item.qty && item.qty !== "—" ? (
                        <>
                          <span>·</span>
                          <span className="tabular-nums-sans">
                            {formatQty(item.qty)}
                          </span>
                        </>
                      ) : null}
                    </div>
                  </div>
                </div>

                {/* Right: Soft Mint/Coral Price Pill (like Ventas green badge) */}
                <div className="shrink-0 text-right">
                  <span
                    className={cn(
                      "inline-flex items-center rounded-full px-2.5 py-1 text-xs font-semibold tabular-nums-sans",
                      isRejected
                        ? "bg-rose-100 text-rose-700"
                        : isBuy
                          ? "bg-[#DCFCE7] text-[#15803D]"
                          : "bg-[#FFE4E6] text-[#BE123C]",
                    )}
                    title={item.rejectReason ?? undefined}
                  >
                    {isRejected
                      ? "Rejected"
                      : item.price === "—"
                        ? "Market"
                        : formatPrice(item.price, venueMeta?.quoteCurrency)}
                  </span>
                </div>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
