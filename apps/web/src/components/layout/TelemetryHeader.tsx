"use client";

import Link from "next/link";
import { ArrowUpRight, Compass, LayoutGrid, LineChart } from "lucide-react";
import { PaperBannerPill } from "@/components/layout/PaperBannerPill";
import type { RealtimeStatus } from "@/hooks/useLiveShowcaseFeed";
import {
  classifyHeartbeatFreshness,
  cn,
  resolveVenueHeartbeat,
} from "@/lib/format";
import { VENUES } from "@/lib/venues";
import type { ShowcaseHeartbeat } from "@/types/showcase";

interface TelemetryHeaderProps {
  heartbeats?: ShowcaseHeartbeat[];
  realtimeStatus?: RealtimeStatus;
  activeRoute?: "terminal" | "venue" | "architecture";
}

const GITHUB_URL =
  process.env.NEXT_PUBLIC_GITHUB_REPO_URL ||
  "https://github.com/xdlolyboo/BaturTrader";

const SHOWCASE_TITLE =
  process.env.NEXT_PUBLIC_SHOWCASE_TITLE || "BaturTrade";

export function TelemetryHeader({
  heartbeats = [],
  realtimeStatus = "live",
  activeRoute = "terminal",
}: TelemetryHeaderProps) {
  const onlineCount =
    heartbeats.length > 0
      ? VENUES.filter(
          (v) =>
            classifyHeartbeatFreshness(
              resolveVenueHeartbeat(heartbeats, v.id),
            ) === "live",
        ).length
      : undefined;

  return (
    <header className="sticky top-0 z-40 py-4 backdrop-blur-md bg-[#F7F8FC]/70">
      <div className="mx-auto flex max-w-[1320px] items-center justify-between gap-3 px-4 sm:px-6">
        {/* Left: Circular Jet-Black Brand Mark (matches reference top-left) */}
        <Link
          href="/"
          className="group flex items-center gap-2.5 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#111318] rounded-full"
        >
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-[#111318] text-xs font-bold tracking-tight text-white shadow-[0_8px_20px_-8px_rgba(17,19,24,0.55)] transition-transform group-hover:scale-[1.03]">
            BT
          </span>
          <span className="hidden sm:inline text-sm font-semibold tracking-tight text-[#111318]">
            {SHOWCASE_TITLE}
          </span>
        </Link>

        {/* Center: Floating Jet-Black Pill Navigation with Pure-White Active Pill */}
        <nav
          aria-label="Primary navigation"
          className="flex items-center gap-1 rounded-full bg-[#111318] p-1.5 shadow-[0_14px_30px_-14px_rgba(17,19,24,0.5)]"
        >
          <Link
            href="/"
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white",
              activeRoute === "terminal"
                ? "bg-white text-[#111318] shadow-xs"
                : "text-white/65 hover:text-white",
            )}
          >
            <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Overview</span>
          </Link>

          <Link
            href="/#charts"
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white",
              activeRoute === "venue"
                ? "bg-white text-[#111318] shadow-xs"
                : "text-white/65 hover:text-white",
            )}
          >
            <LineChart className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Exchanges</span>
          </Link>

          <Link
            href="/architecture"
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white",
              activeRoute === "architecture"
                ? "bg-white text-[#111318] shadow-xs"
                : "text-white/65 hover:text-white",
            )}
          >
            <Compass className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden xs:inline sm:inline">How It Works</span>
          </Link>
        </nav>

        {/* Right: Soft White Live Pill + Circular GitHub Button */}
        <div className="flex items-center gap-2">
          <div className="hidden md:flex">
            <PaperBannerPill
              realtimeStatus={realtimeStatus}
              onlineCount={onlineCount}
              totalVenues={VENUES.length}
            />
          </div>

          <a
            href={GITHUB_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 rounded-full border border-black/[0.06] bg-white/95 px-3.5 py-2 text-xs font-medium text-[#111318] shadow-[0_6px_20px_-10px_rgba(15,23,42,0.18)] transition-colors hover:bg-[#111318] hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111318]"
          >
            <span>GitHub</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </a>
        </div>
      </div>
    </header>
  );
}
