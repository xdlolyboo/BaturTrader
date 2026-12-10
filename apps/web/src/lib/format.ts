import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { VENUES, VENUE_BY_ID } from "@/lib/venues";
import type {
  QuoteCurrency,
  ShowcaseCandle,
  ShowcaseExecution,
  ShowcaseHeartbeat,
  ShowcaseOrder,
  ShowcaseSnapshot,
  VenueBenchmarkRow,
  VenueId,
} from "@/types/showcase";

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

export function parseDecimal(
  value: string | number | null | undefined,
): number | null {
  if (value === null || value === undefined || value === "") return null;
  const num = typeof value === "number" ? value : Number(value);
  return Number.isFinite(num) ? num : null;
}

export function formatCurrency(
  value: string | number | null | undefined,
  currency: QuoteCurrency,
  options?: { showSuffix?: boolean; decimals?: number; signed?: boolean },
): string {
  const num = parseDecimal(value);
  if (num === null) return "—";
  const decimals = options?.decimals ?? 2;
  const showSuffix = options?.showSuffix ?? true;
  const absFormatted = new Intl.NumberFormat("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(Math.abs(num));

  const sign = num < 0 ? "-" : options?.signed && num > 0 ? "+" : "";
  if (currency === "USD") {
    return showSuffix
      ? `${sign}$${absFormatted} USD`
      : `${sign}$${absFormatted}`;
  }
  return showSuffix ? `${sign}${absFormatted} USDT` : `${sign}${absFormatted}`;
}

export function formatPrice(
  value: string | number | null | undefined,
  currency?: QuoteCurrency,
): string {
  const num = parseDecimal(value);
  if (num === null) return "—";
  const decimals = Math.abs(num) >= 100 ? 2 : Math.abs(num) >= 1 ? 4 : 6;
  const formatted = new Intl.NumberFormat("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(num);
  if (!currency) return formatted;
  return currency === "USD" ? `$${formatted}` : `${formatted} USDT`;
}

export function formatQty(value: string | number | null | undefined): string {
  const num = parseDecimal(value);
  if (num === null) return "—";
  const fixed = num.toFixed(6);
  return fixed.replace(/\.?0+$/, "");
}

export function formatSignedPct(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}%`;
}

export function formatLatencyMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) {
    return "—";
  }
  if (ms >= 1000) {
    return `${(ms / 1000).toFixed(2)}s`;
  }
  return `${Math.round(ms)} ms`;
}

export function formatRelativeAge(
  isoOrMs: string | number | null | undefined,
  nowMs: number = Date.now(),
): string {
  if (isoOrMs === null || isoOrMs === undefined) return "—";
  let ageMs: number;
  if (typeof isoOrMs === "number") {
    ageMs = isoOrMs;
  } else {
    const parsed = Date.parse(isoOrMs);
    if (!Number.isFinite(parsed)) return "—";
    ageMs = nowMs - parsed;
  }
  if (!Number.isFinite(ageMs) || ageMs < 0) return "just now";
  const seconds = Math.floor(ageMs / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

export function formatUtcClock(dateOrIso: Date | string): string {
  const d = typeof dateOrIso === "string" ? new Date(dateOrIso) : dateOrIso;
  if (Number.isNaN(d.getTime())) return "--:--:-- UTC";
  return `${d.toISOString().slice(11, 19)} UTC`;
}

export function formatUtcTimeShort(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--:--";
  return d.toISOString().slice(11, 19);
}

export interface CurrencyBookSummary {
  currency: QuoteCurrency;
  equity: number;
  unrealizedPnl: number;
  venueCount: number;
  venues: VenueId[];
}

export interface IsolatedCurrencyTotals {
  usdBook: CurrencyBookSummary | null;
  usdtBooksCombined: CurrencyBookSummary | null;
}

/**
 * Computes strictly isolated monetary totals per quote currency.
 * USD (alpaca_paper) and USDT (binance_testnet + bybit_testnet + okx_demo)
 * are NEVER summed together.
 */
export function computeCurrencyIsolatedTotals(
  snapshots: ShowcaseSnapshot[],
): IsolatedCurrencyTotals {
  const latestByVenue = getLatestSnapshotsByVenue(snapshots);

  let usdEquity = 0;
  let usdPnl = 0;
  const usdVenues: VenueId[] = [];

  let usdtEquity = 0;
  let usdtPnl = 0;
  const usdtVenues: VenueId[] = [];

  for (const venue of VENUES) {
    const snap = latestByVenue[venue.id];
    if (!snap) continue;
    const eq = parseDecimal(snap.equity);
    const pnl = parseDecimal(snap.unrealized_pnl) ?? 0;
    if (eq === null) continue;

    if (venue.quoteCurrency === "USD") {
      usdEquity += eq;
      usdPnl += pnl;
      usdVenues.push(venue.id);
    } else {
      usdtEquity += eq;
      usdtPnl += pnl;
      usdtVenues.push(venue.id);
    }
  }

  return {
    usdBook:
      usdVenues.length > 0
        ? {
            currency: "USD",
            equity: usdEquity,
            unrealizedPnl: usdPnl,
            venueCount: usdVenues.length,
            venues: usdVenues,
          }
        : null,
    usdtBooksCombined:
      usdtVenues.length > 0
        ? {
            currency: "USDT",
            equity: usdtEquity,
            unrealizedPnl: usdtPnl,
            venueCount: usdtVenues.length,
            venues: usdtVenues,
          }
        : null,
  };
}

export function getLatestSnapshotsByVenue(
  snapshots: ShowcaseSnapshot[],
): Partial<Record<VenueId, ShowcaseSnapshot>> {
  const latest: Partial<Record<VenueId, ShowcaseSnapshot>> = {};
  for (const snap of snapshots) {
    const existing = latest[snap.venue];
    if (!existing || Date.parse(snap.ts) > Date.parse(existing.ts)) {
      latest[snap.venue] = snap;
    }
  }
  return latest;
}

export interface NormalizedReturnPoint {
  ts: string;
  timeMs: number;
  pctReturn: number;
}

export function computeNormalizedReturnSeries(
  snapshots: ShowcaseSnapshot[],
): Record<VenueId, NormalizedReturnPoint[]> {
  const grouped: Record<VenueId, ShowcaseSnapshot[]> = {
    alpaca_paper: [],
    binance_testnet: [],
    bybit_testnet: [],
    okx_demo: [],
  };

  for (const snap of snapshots) {
    if (snap.venue in grouped) {
      grouped[snap.venue].push(snap);
    }
  }

  const result: Record<VenueId, NormalizedReturnPoint[]> = {
    alpaca_paper: [],
    binance_testnet: [],
    bybit_testnet: [],
    okx_demo: [],
  };

  for (const venue of VENUES) {
    const rows = grouped[venue.id]
      .slice()
      .sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));

    let baseline: number | null = null;
    for (const row of rows) {
      const eq = parseDecimal(row.equity);
      const timeMs = Date.parse(row.ts);
      if (eq === null || !Number.isFinite(timeMs)) continue;
      if (baseline === null) {
        if (eq <= 0) continue;
        baseline = eq;
      }
      const pctReturn = ((eq - baseline) / baseline) * 100;
      if (Number.isFinite(pctReturn)) {
        result[venue.id].push({ ts: row.ts, timeMs, pctReturn });
      }
    }
  }

  return result;
}

export function compute24hReturnPct(
  snapshots: ShowcaseSnapshot[],
  venue: VenueId,
): number | null {
  const rows = snapshots
    .filter((s) => s.venue === venue)
    .sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
  if (rows.length < 2) return null;
  const first = parseDecimal(rows[0]?.equity);
  const last = parseDecimal(rows[rows.length - 1]?.equity);
  if (first === null || last === null || first <= 0) return null;
  return ((last - first) / first) * 100;
}

export type HeartbeatFreshness =
  | "live"
  | "stale"
  | "offline"
  | "paused"
  | "killed";

export function resolveVenueHeartbeat(
  heartbeats: ShowcaseHeartbeat[],
  venue: VenueId,
): ShowcaseHeartbeat | undefined {
  const matching = heartbeats.filter((h) => h.venue === venue);
  if (matching.length === 0) return undefined;
  // Prefer executor heartbeat for status, or newest updated_at
  return matching.sort((a, b) => {
    const aExec = a.service_name.startsWith("executor") ? 1 : 0;
    const bExec = b.service_name.startsWith("executor") ? 1 : 0;
    if (aExec !== bExec) return bExec - aExec;
    return Date.parse(b.updated_at) - Date.parse(a.updated_at);
  })[0];
}

export function resolveIngestHeartbeat(
  heartbeats: ShowcaseHeartbeat[],
  venue: VenueId,
): ShowcaseHeartbeat | undefined {
  const source = VENUE_BY_ID[venue].source.toLowerCase();
  const matching = heartbeats.filter(
    (h) =>
      h.service_name.startsWith("ingest") &&
      (h.venue === venue || h.service_name.toLowerCase().includes(source)),
  );
  if (matching.length === 0) return undefined;
  return matching.sort(
    (a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at),
  )[0];
}

export function classifyHeartbeatFreshness(
  hb: ShowcaseHeartbeat | undefined,
  nowMs: number = Date.now(),
): HeartbeatFreshness {
  if (!hb) return "offline";
  if (hb.status === "killed") return "killed";
  if (hb.status === "paused") return "paused";
  if (hb.status === "standby") return "stale";

  const updatedMs = Date.parse(hb.updated_at);
  if (!Number.isFinite(updatedMs)) return "offline";
  const ageMs = nowMs - updatedMs;

  if (ageMs <= 90_000) {
    return hb.ws_connected && hb.status === "online" ? "live" : "stale";
  }
  if (ageMs <= 300_000) {
    return "stale";
  }
  return "offline";
}

export function isThinBookAdvisory(
  venue: VenueId,
  hb: ShowcaseHeartbeat | undefined,
): boolean {
  if (venue !== "binance_testnet" || !hb) return false;
  return (
    hb.ws_connected === true &&
    hb.last_bar_age_ms !== null &&
    hb.last_bar_age_ms > 120_000
  );
}

export function computeVenueBenchmarks(
  orders: ShowcaseOrder[],
  executions: ShowcaseExecution[],
  snapshots: ShowcaseSnapshot[],
): VenueBenchmarkRow[] {
  const latestSnapshots = getLatestSnapshotsByVenue(snapshots);
  const execsByOrderId = new Map<string, ShowcaseExecution[]>();
  for (const ex of executions) {
    const list = execsByOrderId.get(ex.order_id);
    if (list) list.push(ex);
    else execsByOrderId.set(ex.order_id, [ex]);
  }

  return VENUES.map((meta) => {
    const venueOrders = orders.filter((o) => o.venue === meta.id);
    const venueExecs = executions.filter((e) => e.venue === meta.id);

    const totalOrders = venueOrders.length;
    const filledOrders = venueOrders.filter(
      (o) => o.status.toUpperCase() === "FILLED",
    ).length;
    const rejectedOrders = venueOrders.filter(
      (o) => o.status.toUpperCase() === "REJECTED",
    ).length;
    const rejectRatePct =
      totalOrders > 0 ? (rejectedOrders / totalOrders) * 100 : 0;

    let latencySum = 0;
    let latencyCount = 0;
    for (const order of venueOrders) {
      if (order.status.toUpperCase() !== "FILLED") continue;
      const createdMs = Date.parse(order.created_at);
      const fills = execsByOrderId.get(order.order_id);
      const endMs =
        fills && fills.length > 0
          ? Math.max(...fills.map((f) => Date.parse(f.ts)))
          : Date.parse(order.updated_at);
      if (
        Number.isFinite(createdMs) &&
        Number.isFinite(endMs) &&
        endMs >= createdMs
      ) {
        latencySum += endMs - createdMs;
        latencyCount += 1;
      }
    }

    const totalFees24h = venueExecs.reduce(
      (acc, ex) => acc + (parseDecimal(ex.fee) ?? 0),
      0,
    );

    return {
      venue: meta.id,
      quoteCurrency: meta.quoteCurrency,
      totalOrders,
      filledOrders,
      rejectedOrders,
      rejectRatePct,
      avgLifecycleMs: latencyCount > 0 ? latencySum / latencyCount : null,
      totalFees24h,
      latestEquity: latestSnapshots[meta.id]?.equity ?? null,
      return24hPct: compute24hReturnPct(snapshots, meta.id),
    };
  });
}

export function normalizeAndSortCandles(
  candles: ShowcaseCandle[],
): ShowcaseCandle[] {
  const byTime = new Map<number, ShowcaseCandle>();
  for (const c of candles) {
    if (!Number.isFinite(c.timeSec)) continue;
    byTime.set(c.timeSec, c);
  }
  return Array.from(byTime.values()).sort((a, b) => a.timeSec - b.timeSec);
}
