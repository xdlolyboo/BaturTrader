"use client";

import { useState } from "react";
import {
  Activity,
  Bot,
  Database,
  Globe,
  Layers,
  Lock,
  Radio,
  ShieldCheck,
} from "lucide-react";
import { cn } from "@/lib/format";

interface TopologyNode {
  id: string;
  title: string;
  subtitle: string;
  zone: "Private Trading Plane" | "Data & Security Plane" | "Public Edge";
  iconBg: string;
  summary: string;
  details: string[];
}

const NODES: readonly TopologyNode[] = [
  {
    id: "ingest",
    title: "Market Data Ingest",
    subtitle: "4 live exchange price feeds",
    zone: "Private Trading Plane",
    iconBg: "bg-sky-100 text-sky-700",
    summary:
      "Connects independently to Alpaca, Binance, Bybit, and OKX public market streams, saving clean 1-minute price bars.",
    details: [
      "Strict 1:1 exchange isolation so prices never mix across platforms",
      "Publishes live connection status every 15 seconds",
      "Feeds both the decision engine and the public live charts",
    ],
  },
  {
    id: "engine",
    title: "Decision Engine",
    subtitle: "Strategy evaluation & risk checks",
    zone: "Private Trading Plane",
    iconBg: "bg-violet-100 text-violet-700",
    summary:
      "Evaluates each exchange's price history and runs pre-trade risk limits before issuing buy or sell commands.",
    details: [
      "Open-core interface in GitHub with private strategy plugins",
      "Protected by distributed leader leases to prevent duplicate orders",
      "Private signal audit data stays strictly locked away from the public web",
    ],
  },
  {
    id: "executors",
    title: "4× Trade Executors",
    subtitle: "Alpaca · Binance · Bybit · OKX",
    zone: "Private Trading Plane",
    iconBg: "bg-amber-100 text-amber-800",
    summary:
      "Four isolated paper-trading workers send simulated orders to each exchange with idempotency and sandbox checks.",
    details: [
      "Fail-closed paper gate blocks any non-sandbox exchange endpoint",
      "Keeps USD (Alpaca) and USDT (Binance, Bybit, OKX) accounts separate",
      "Safe rolling restarts without leaving orphaned orders behind",
    ],
  },
  {
    id: "redis",
    title: "Redis Message Bus",
    subtitle: "Real-time streams & safety switches",
    zone: "Private Trading Plane",
    iconBg: "bg-rose-100 text-rose-700",
    summary:
      "Fast internal message queue connecting price feeds, strategy decisions, executors, and Telegram alerts.",
    details: [
      "Never exposed to public browsers",
      "Coordinates live kill switches and per-exchange pause controls",
      "Carries market ticks and order lifecycle events internally",
    ],
  },
  {
    id: "telegram",
    title: "Telegram Control Bot",
    subtitle: "Private remote operator controls",
    zone: "Private Trading Plane",
    iconBg: "bg-emerald-100 text-emerald-700",
    summary:
      "Private chat bot allowing the operator to inspect balances, pause trading, or stop an exchange from their phone.",
    details: [
      "Completely separated from the public web showcase",
      "Restricted by operator chat ID with confirmation for critical actions",
      "Zero web admin login screen to expose or attack",
    ],
  },
  {
    id: "supabase",
    title: "Supabase PostgreSQL",
    subtitle: "Row-Level Security & live streams",
    zone: "Data & Security Plane",
    iconBg: "bg-[#DCFCE7] text-[#15803D]",
    summary:
      "Acts as a strict firewall: only the 5 public showcase tables can be read by visitors; all private strategy tables are locked.",
    details: [
      "Public read-only tables: candles, balances, orders, fills, and health status",
      "Internal strategy & sentiment tables deny all anonymous access",
      "Streams updates to visitors over WebSockets automatically",
    ],
  },
  {
    id: "vercel",
    title: "Public Live Dashboard",
    subtitle: "Next.js 15 · Public Read-Only",
    zone: "Public Edge",
    iconBg: "bg-[#111318] text-white",
    summary:
      "This lightweight public showcase scales cleanly for visitors while keeping zero direct connections to the trading servers.",
    details: [
      "Zero traffic ever touches the private trading engines or Redis",
      "Uses only a public read-only key in the browser",
      "No login wall, no cookies required, 100% read-only",
    ],
  },
];

export function TopologyDiagram() {
  const [activeId, setActiveId] = useState<string>("supabase");
  const activeNode = NODES.find((n) => n.id === activeId) ?? NODES[0];

  const getIcon = (id: string) => {
    switch (id) {
      case "ingest":
        return <Radio className="h-4 w-4" aria-hidden="true" />;
      case "engine":
        return <Bot className="h-4 w-4" aria-hidden="true" />;
      case "executors":
        return <Layers className="h-4 w-4" aria-hidden="true" />;
      case "redis":
        return <Activity className="h-4 w-4" aria-hidden="true" />;
      case "telegram":
        return <ShieldCheck className="h-4 w-4" aria-hidden="true" />;
      case "supabase":
        return <Database className="h-4 w-4" aria-hidden="true" />;
      default:
        return <Globe className="h-4 w-4" aria-hidden="true" />;
    }
  };

  return (
    <section
      aria-labelledby="topology-heading"
      className="panel-surface rounded-[24px] p-5 sm:p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2
            id="topology-heading"
            className="text-base font-semibold text-[#111318]"
          >
            Interactive System Map
          </h2>
          <p className="mt-0.5 text-xs text-[#6B7280]">
            Click any component to see how data flows safely from the exchanges
            to this dashboard.
          </p>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full bg-[#DCFCE7] px-3 py-1 text-xs font-medium text-[#15803D]">
          <Lock className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Public &amp; Private Planes Isolated</span>
        </span>
      </div>

      <div className="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Column 1: Private Trading Loop */}
        <div className="rounded-2xl bg-[#F7F8FC] p-4 space-y-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#7C8496]">
            1. Private Trading Agents
          </div>
          {NODES.filter((n) => n.zone === "Private Trading Plane").map(
            (node) => (
              <button
                key={node.id}
                type="button"
                onClick={() => setActiveId(node.id)}
                aria-pressed={activeId === node.id}
                className={cn(
                  "w-full rounded-2xl border p-3 text-left transition-all",
                  activeId === node.id
                    ? "border-[#111318] bg-white shadow-sm"
                    : "border-black/[0.05] bg-white/80 hover:border-black/15",
                )}
              >
                <div className="flex items-center gap-3">
                  <span
                    className={cn(
                      "flex h-8 w-8 shrink-0 items-center justify-center rounded-full",
                      node.iconBg,
                    )}
                  >
                    {getIcon(node.id)}
                  </span>
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-[#111318]">
                      {node.title}
                    </div>
                    <div className="truncate text-[11px] text-[#7C8496]">
                      {node.subtitle}
                    </div>
                  </div>
                </div>
              </button>
            ),
          )}
        </div>

        {/* Column 2: Supabase Firewall */}
        <div className="rounded-2xl bg-[#F7F8FC] p-4 flex flex-col justify-between space-y-3">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#15803D]">
            2. Security &amp; Live Data Layer
          </div>

          <button
            type="button"
            onClick={() => setActiveId("supabase")}
            aria-pressed={activeId === "supabase"}
            className={cn(
              "w-full rounded-2xl border p-3.5 text-left transition-all",
              activeId === "supabase"
                ? "border-[#111318] bg-white shadow-sm"
                : "border-black/[0.05] bg-white/80 hover:border-black/15",
            )}
          >
            <div className="flex items-center gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#DCFCE7] text-[#15803D]">
                <Database className="h-4 w-4" aria-hidden="true" />
              </span>
              <div>
                <div className="text-xs font-semibold text-[#111318]">
                  Supabase PostgreSQL
                </div>
                <div className="text-[11px] text-[#7C8496]">
                  Row-Level Security + Realtime
                </div>
              </div>
            </div>
          </button>

          <div className="space-y-2.5 text-xs">
            <div className="rounded-2xl border border-emerald-200/80 bg-[#ECFDF5] p-3.5">
              <div className="font-semibold text-[#15803D]">
                Public Read-Only Feed
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-[#374151]">
                Live prices, simulated balances, executed orders, trades, and
                exchange status.
              </p>
            </div>

            <div className="rounded-2xl border border-rose-200/80 bg-[#FFF1F2] p-3.5">
              <div className="font-semibold text-[#BE123C]">
                Private Locked Tables
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-[#374151]">
                Internal strategy signals and sentiment records are blocked from
                public access.
              </p>
            </div>
          </div>
        </div>

        {/* Column 3: Public Web + Inspector */}
        <div className="rounded-2xl bg-[#F7F8FC] p-4 flex flex-col justify-between space-y-3">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#525866]">
            3. Public Showcase
          </div>

          <button
            type="button"
            onClick={() => setActiveId("vercel")}
            aria-pressed={activeId === "vercel"}
            className={cn(
              "w-full rounded-2xl border p-3.5 text-left transition-all",
              activeId === "vercel"
                ? "border-[#111318] bg-white shadow-sm"
                : "border-black/[0.05] bg-white/80 hover:border-black/15",
            )}
          >
            <div className="flex items-center gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#111318] text-white">
                <Globe className="h-4 w-4" aria-hidden="true" />
              </span>
              <div>
                <div className="text-xs font-semibold text-[#111318]">
                  BaturTrade Web UI
                </div>
                <div className="text-[11px] text-[#7C8496]">
                  Next.js 15 · Live Read-Only View
                </div>
              </div>
            </div>
          </button>

          <div className="flex-1 rounded-2xl border border-black/[0.05] bg-white p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold text-[#111318]">
                {activeNode.title}
              </span>
              <span className="rounded-full bg-[#F3F4F8] px-2.5 py-0.5 text-[10px] font-medium text-[#525866]">
                {activeNode.zone}
              </span>
            </div>
            <p className="mt-2 text-xs leading-relaxed text-[#6B7280]">
              {activeNode.summary}
            </p>
            <ul className="mt-3 space-y-2 text-xs text-[#374151]">
              {activeNode.details.map((item) => (
                <li key={item} className="flex items-start gap-2">
                  <span
                    className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#111318]"
                    aria-hidden="true"
                  />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </section>
  );
}
