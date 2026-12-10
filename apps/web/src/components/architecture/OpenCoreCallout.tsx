import {
  CheckCircle2,
  GitBranch,
  KeyRound,
  Lock,
  RefreshCw,
  ShieldAlert,
  Split,
} from "lucide-react";

const HIGHLIGHTS = [
  {
    title: "Isolated Exchanges",
    icon: Split,
    body: "Alpaca (USD) and Binance, Bybit, and OKX (USDT) run in separate workers. Different currencies are never mixed together.",
  },
  {
    title: "Safe Restarts",
    icon: RefreshCw,
    body: "Leader locks prevent duplicate trades during deployments while keeping resting orders clean and predictable.",
  },
  {
    title: "Zero Server Exposure",
    icon: ShieldAlert,
    body: "Visitors read live snapshots and market updates through Supabase Realtime—never directly touching the trading servers.",
  },
  {
    title: "Strict Paper Gate",
    icon: KeyRound,
    body: "Every exchange request is validated against official sandbox URLs so real money can never be placed at risk.",
  },
] as const;

const OPEN_SOURCE_ITEMS = [
  "Live market price ingestion across Alpaca, Binance, Bybit, and OKX",
  "Four isolated paper-trading broker adapters with built-in risk limits",
  "Order management state machine, paper URL guard, and leader locks",
  "Remote Telegram bot for checking status and pausing agents safely",
  "PostgreSQL schema migrations and Row-Level Security firewall rules",
  "This clean public Next.js 15 live showcase dashboard",
] as const;

const PRIVATE_ITEMS = [
  "Proprietary trading strategies loaded privately at runtime",
  "Internal strategy signal & NLP audit tables blocked from public reads",
  "Exchange sandbox keys and Telegram tokens kept strictly in private secrets",
] as const;

export function OpenCoreCallout() {
  return (
    <div className="space-y-5">
      <section aria-label="Core engineering principles">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {HIGHLIGHTS.map((item) => {
            const Icon = item.icon;
            return (
              <article
                key={item.title}
                className="panel-surface rounded-[24px] p-5"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-[#111318]">
                    {item.title}
                  </h3>
                  <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#111318] text-white">
                    <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  </span>
                </div>
                <p className="mt-3 text-xs leading-relaxed text-[#6B7280]">
                  {item.body}
                </p>
              </article>
            );
          })}
        </div>
      </section>

      <section
        aria-labelledby="opencore-heading"
        className="grid grid-cols-1 gap-5 lg:grid-cols-2"
      >
        <div className="panel-surface rounded-[24px] p-6">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#DCFCE7] text-[#15803D]">
              <GitBranch className="h-4 w-4" aria-hidden="true" />
            </span>
            <h2
              id="opencore-heading"
              className="text-base font-semibold text-[#111318]"
            >
              Open Source Infrastructure
            </h2>
          </div>
          <p className="mt-2 text-xs leading-relaxed text-[#6B7280]">
            The full execution engine, exchange connectors, database security
            policies, and dashboard UI are open for review on GitHub.
          </p>
          <ul className="mt-4 space-y-2.5 text-xs text-[#374151]">
            {OPEN_SOURCE_ITEMS.map((item) => (
              <li key={item} className="flex items-start gap-2.5">
                <CheckCircle2
                  className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                  aria-hidden="true"
                />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>

        <div className="panel-surface rounded-[24px] p-6">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-amber-100 text-amber-800">
              <Lock className="h-4 w-4" aria-hidden="true" />
            </span>
            <h2 className="text-base font-semibold text-[#111318]">
              Kept Private
            </h2>
          </div>
          <p className="mt-2 text-xs leading-relaxed text-[#6B7280]">
            Trading logic and API credentials remain strictly isolated from the
            public repository and live showcase.
          </p>
          <ul className="mt-4 space-y-2.5 text-xs text-[#374151]">
            {PRIVATE_ITEMS.map((item) => (
              <li key={item} className="flex items-start gap-2.5">
                <Lock
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700"
                  aria-hidden="true"
                />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>
    </div>
  );
}
