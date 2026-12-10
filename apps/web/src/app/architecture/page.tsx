import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft, ArrowUpRight } from "lucide-react";
import { OpenCoreCallout } from "@/components/architecture/OpenCoreCallout";
import { TopologyDiagram } from "@/components/architecture/TopologyDiagram";
import { TelemetryHeader } from "@/components/layout/TelemetryHeader";

export const metadata: Metadata = {
  title: "How It Works · Architecture",
  description:
    "How BaturTrade's automated trading agents connect to four exchanges, isolate paper accounts, and stream live results publicly.",
};

const GITHUB_URL =
  process.env.NEXT_PUBLIC_GITHUB_REPO_URL ||
  "https://github.com/xdlolyboo/BaturTrader";

export default function ArchitecturePage() {
  return (
    <div className="min-h-screen flex flex-col">
      <TelemetryHeader activeRoute="architecture" />

      <main className="mx-auto w-full max-w-[1320px] flex-1 space-y-6 px-4 pb-12 pt-3 sm:px-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 text-xs font-medium text-[#525866] hover:text-[#111318]"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Back to Overview</span>
            </Link>
            <h1 className="text-3xl font-semibold tracking-tight text-[#111318]">
              How BaturTrade Works
            </h1>
            <p className="max-w-2xl text-sm leading-relaxed text-[#6B7280]">
              Built for safety and reliability across four paper-trading
              exchanges—separating the public live dashboard from the private
              trading engines.
            </p>
          </div>

          <a
            href={GITHUB_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 rounded-full bg-[#111318] px-4 py-2.5 text-xs font-medium text-white shadow-sm transition-opacity hover:opacity-90"
          >
            <span>View Source on GitHub</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </a>
        </div>

        <TopologyDiagram />

        <OpenCoreCallout />
      </main>

      <footer className="py-6">
        <div className="mx-auto flex max-w-[1320px] flex-wrap items-center justify-between gap-2 px-4 text-xs text-[#7C8496] sm:px-6">
          <span>BaturTrade · Public Read-Only Showcase</span>
          <span>Remote operator controls isolated to Telegram</span>
        </div>
      </footer>
    </div>
  );
}
