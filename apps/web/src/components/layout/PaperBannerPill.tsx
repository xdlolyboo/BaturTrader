"use client";

import type { RealtimeStatus } from "@/hooks/useLiveShowcaseFeed";
import { cn } from "@/lib/format";

interface PaperBannerPillProps {
  realtimeStatus?: RealtimeStatus;
  onlineCount?: number;
  totalVenues?: number;
}

export function PaperBannerPill({
  realtimeStatus = "live",
  onlineCount,
  totalVenues = 4,
}: PaperBannerPillProps) {
  const isLive = realtimeStatus === "live";
  const isStandby = realtimeStatus === "standby";

  const dotColor = isLive
    ? "bg-emerald-500"
    : isStandby
      ? "bg-slate-400"
      : "bg-amber-500";

  const label =
    isLive && onlineCount !== undefined
      ? `Live · ${onlineCount}/${totalVenues} Active`
      : isLive
        ? "Live Feed"
        : isStandby
          ? "Demo Mode"
          : "Reconnecting";

  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 rounded-full border border-black/[0.06] bg-white/95 px-3.5 py-2 text-xs font-medium text-[#111318] shadow-[0_6px_20px_-10px_rgba(15,23,42,0.18)]",
      )}
      title="Public read-only view streaming live simulated paper accounts"
    >
      <span className="relative flex h-2 w-2" aria-hidden="true">
        {isLive ? (
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
        ) : null}
        <span
          className={cn("relative inline-flex h-2 w-2 rounded-full", dotColor)}
        />
      </span>
      <span>{label}</span>
    </span>
  );
}
