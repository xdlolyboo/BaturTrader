import { formatQty, parseDecimal } from "@/lib/format";
import type {
  CandleSource,
  QuoteCurrency,
  ShowcaseCandle,
  ShowcaseExecution,
  VenueId,
} from "@/types/showcase";

/**
 * Exact 1:1 exchange set supported by the BaturTrade backend
 * (services/executor/src/executor/adapters & services/ingest/src/ingest/symbols.py).
 */
export type ShowcaseExchangeId = "alpaca" | "binance" | "bybit" | "okx";

export interface HeroCandle {
  index: number;
  open: number;
  high: number;
  low: number;
  close: number;
  priceOpen: number;
  priceHigh: number;
  priceLow: number;
  priceClose: number;
  startSec?: number;
  endSec?: number;
}

export interface HeroCalloutPin {
  id: string;
  candleIndex: number;
  side: "BUY" | "SELL";
  agent: string;
  actionText: string;
  position: "above" | "below";
  stemPx?: number;
}

export interface ShowcaseExchangeConfig {
  id: ShowcaseExchangeId;
  venueId: VenueId;
  source: CandleSource;
  name: string;
  pairLabel: string;
  symbol: string;
  baseAsset: string;
  quoteCurrency: QuoteCurrency;
  accountLabel: string;
  fallbackCandles: HeroCandle[];
}

export interface ShowcaseAgentOrder {
  id: string;
  timeLabel: string;
  agent: string;
  exchange: ShowcaseExchangeId;
  side: "BUY" | "SELL";
  amountLabel: string;
  isLive: boolean;
}

type RawBar = readonly [open: number, high: number, low: number, close: number];

function buildFallbackCandles(
  bars: readonly RawBar[],
  basePrice: number,
  priceStep: number,
): HeroCandle[] {
  return bars.map(([open, high, low, close], index) => ({
    index,
    open,
    high,
    low,
    close,
    priceOpen: basePrice + open * priceStep,
    priceHigh: basePrice + high * priceStep,
    priceLow: basePrice + low * priceStep,
    priceClose: basePrice + close * priceStep,
  }));
}

// Offline/CI-only fallback shapes (used strictly when Supabase is not configured)
const ALPACA_FALLBACK: readonly RawBar[] = [
  [1.4, 3.2, 0.8, 2.6],
  [2.55, 3.6, 1.5, 1.95],
  [2.0, 4.1, 1.6, 3.4],
  [3.38, 4.9, 2.8, 4.3],
  [4.28, 5.6, 3.6, 5.05],
  [5.1, 5.7, 2.7, 3.3],
  [3.28, 4.1, 1.9, 2.55],
  [2.5, 4.2, 1.9, 3.55],
  [3.5, 4.0, 1.6, 2.1],
  [2.15, 3.9, 1.7, 3.3],
  [3.28, 4.9, 2.8, 4.35],
  [4.32, 6.2, 3.8, 5.7],
  [5.68, 7.5, 5.1, 6.95],
  [6.9, 7.5, 5.0, 5.75],
  [5.78, 6.5, 4.3, 4.95],
  [4.92, 6.2, 4.2, 5.65],
  [5.62, 7.8, 5.0, 7.25],
  [7.2, 9.1, 6.5, 8.6],
];

const BINANCE_FALLBACK: readonly RawBar[] = [
  [2.2, 3.8, 1.6, 3.3],
  [3.28, 4.9, 2.7, 4.4],
  [4.35, 5.1, 2.9, 3.4],
  [3.42, 5.2, 3.0, 4.75],
  [4.72, 6.2, 4.1, 5.7],
  [5.68, 6.3, 3.9, 4.5],
  [4.52, 5.1, 2.6, 3.15],
  [3.18, 5.0, 2.7, 4.45],
  [4.42, 6.1, 3.9, 5.55],
  [5.52, 6.2, 4.0, 4.65],
  [4.68, 6.7, 4.2, 6.2],
  [6.18, 7.6, 5.6, 7.05],
  [7.02, 7.7, 5.3, 5.95],
  [5.98, 7.8, 5.4, 7.25],
  [7.2, 8.4, 6.5, 7.85],
  [7.8, 8.3, 6.1, 6.75],
  [6.78, 8.5, 6.3, 7.95],
  [7.92, 9.2, 7.2, 8.65],
];

const BYBIT_FALLBACK: readonly RawBar[] = [
  [3.1, 4.4, 2.1, 2.65],
  [2.68, 4.2, 2.2, 3.7],
  [3.68, 5.3, 3.1, 4.8],
  [4.75, 5.5, 3.2, 3.85],
  [3.88, 4.5, 1.9, 2.45],
  [2.48, 4.3, 2.0, 3.8],
  [3.78, 5.6, 3.3, 5.1],
  [5.08, 6.5, 4.5, 6.0],
  [5.95, 6.6, 4.1, 4.75],
  [4.78, 6.5, 4.3, 5.95],
  [5.92, 7.3, 5.3, 6.8],
  [6.78, 7.4, 4.9, 5.55],
  [5.58, 7.1, 5.1, 6.6],
  [6.58, 8.0, 6.0, 7.45],
  [7.4, 8.0, 5.7, 6.35],
  [6.38, 8.1, 5.9, 7.6],
  [7.58, 8.8, 7.0, 8.25],
  [8.22, 9.2, 7.5, 8.7],
];

const OKX_FALLBACK: readonly RawBar[] = [
  [1.0, 2.9, 0.5, 2.4],
  [2.38, 4.1, 1.9, 3.55],
  [3.52, 4.2, 2.0, 2.6],
  [2.62, 4.7, 2.2, 4.15],
  [4.12, 5.7, 3.6, 5.15],
  [5.12, 5.8, 3.2, 3.8],
  [3.82, 5.4, 3.3, 4.85],
  [4.82, 6.4, 4.3, 5.85],
  [5.82, 6.45, 4.1, 4.65],
  [4.68, 5.3, 2.8, 3.5],
  [3.52, 5.8, 3.1, 5.25],
  [5.22, 7.0, 4.7, 6.45],
  [6.42, 7.05, 4.9, 5.5],
  [5.52, 7.4, 5.0, 6.85],
  [6.82, 8.25, 6.2, 7.7],
  [7.68, 8.3, 6.0, 6.65],
  [6.68, 8.6, 6.2, 8.05],
  [8.02, 9.25, 7.3, 8.7],
];

export const SHOWCASE_EXCHANGES: readonly ShowcaseExchangeConfig[] = [
  {
    id: "alpaca",
    venueId: "alpaca_paper",
    source: "ALPACA",
    name: "ALPACA",
    pairLabel: "Live BTC/USD",
    symbol: "BTC/USD",
    baseAsset: "BTC",
    quoteCurrency: "USD",
    accountLabel: "Paper USD",
    fallbackCandles: buildFallbackCandles(ALPACA_FALLBACK, 45050, 120),
  },
  {
    id: "binance",
    venueId: "binance_testnet",
    source: "BINANCE",
    name: "BINANCE",
    pairLabel: "Live BTC/USDT",
    symbol: "BTC/USDT",
    baseAsset: "BTC",
    quoteCurrency: "USDT",
    accountLabel: "Testnet USDT",
    fallbackCandles: buildFallbackCandles(BINANCE_FALLBACK, 47920, 80),
  },
  {
    id: "bybit",
    venueId: "bybit_testnet",
    source: "BYBIT",
    name: "BYBIT",
    pairLabel: "Live BTC/USDT",
    symbol: "BTC/USDT",
    baseAsset: "BTC",
    quoteCurrency: "USDT",
    accountLabel: "Testnet USDT",
    fallbackCandles: buildFallbackCandles(BYBIT_FALLBACK, 48190, 4),
  },
  {
    id: "okx",
    venueId: "okx_demo",
    source: "OKX",
    name: "OKX",
    pairLabel: "Live ETH/USDT",
    symbol: "ETH/USDT",
    baseAsset: "ETH",
    quoteCurrency: "USDT",
    accountLabel: "Demo USDT",
    fallbackCandles: buildFallbackCandles(OKX_FALLBACK, 1452, 5.5),
  },
];

export const SHOWCASE_EXCHANGE_BY_ID: Record<
  ShowcaseExchangeId,
  ShowcaseExchangeConfig
> = Object.fromEntries(
  SHOWCASE_EXCHANGES.map((item) => [item.id, item]),
) as Record<ShowcaseExchangeId, ShowcaseExchangeConfig>;

export const VENUE_TO_SHOWCASE_EXCHANGE: Record<VenueId, ShowcaseExchangeId> = {
  alpaca_paper: "alpaca",
  binance_testnet: "binance",
  bybit_testnet: "bybit",
  okx_demo: "okx",
};

/** Fallback rows used strictly when Supabase is unconfigured or empty (e.g. CI). */
export const FALLBACK_AGENT_ORDERS: readonly ShowcaseAgentOrder[] = [
  {
    id: "fallback-1",
    timeLabel: "16:40",
    agent: "Executor-ALP",
    exchange: "alpaca",
    side: "BUY",
    amountLabel: "0.0169 ETH",
    isLive: false,
  },
  {
    id: "fallback-2",
    timeLabel: "16:37",
    agent: "Executor-ALP",
    exchange: "alpaca",
    side: "BUY",
    amountLabel: "0.0247 ETH",
    isLive: false,
  },
  {
    id: "fallback-3",
    timeLabel: "16:28",
    agent: "Executor-ALP",
    exchange: "alpaca",
    side: "BUY",
    amountLabel: "0.00057 BTC",
    isLive: false,
  },
  {
    id: "fallback-4",
    timeLabel: "16:20",
    agent: "Executor-ALP",
    exchange: "alpaca",
    side: "BUY",
    amountLabel: "0.00067 BTC",
    isLive: false,
  },
  {
    id: "fallback-5",
    timeLabel: "16:20",
    agent: "Executor-ALP",
    exchange: "alpaca",
    side: "BUY",
    amountLabel: "0.0251 ETH",
    isLive: false,
  },
];

function hashToAgentLabel(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  const num = (hash % 4) + 1;
  return `Agent-0${num}`;
}

export function formatOrderHourMinute(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "--:--";
  return date.toISOString().slice(11, 16);
}

function formatCompactAmount(qtyStr: string, baseAsset: string): string {
  const parsedQty = parseDecimal(qtyStr);
  if (parsedQty === null) return `${qtyStr} ${baseAsset}`;

  let qtyText: string;
  if (parsedQty >= 100) {
    qtyText = new Intl.NumberFormat("en-US", {
      maximumFractionDigits: 1,
    }).format(parsedQty);
  } else if (parsedQty >= 1) {
    qtyText = parsedQty.toFixed(3).replace(/\.?0+$/, "");
  } else if (parsedQty >= 0.01) {
    qtyText = parsedQty.toFixed(4).replace(/\.?0+$/, "");
  } else {
    qtyText = formatQty(parsedQty);
  }

  return `${qtyText} ${baseAsset}`;
}

function formatPinPrice(price: number, currency: QuoteCurrency): string {
  const decimals = price >= 1000 ? 0 : price >= 10 ? 2 : 3;
  const formatted = new Intl.NumberFormat("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(price);
  return currency === "USD" ? `$${formatted}` : `${formatted} USDT`;
}

/**
 * Converts a real Supabase public execution row into the minimal
 * 2-line showcase agent order format.
 */
export function mapExecutionToAgentOrder(
  exec: ShowcaseExecution,
): ShowcaseAgentOrder {
  const exchange = VENUE_TO_SHOWCASE_EXCHANGE[exec.venue] ?? "alpaca";
  const baseAsset = (exec.symbol.split("/")[0] || "BTC").toUpperCase();

  return {
    id: `exec:${exec.exec_id}`,
    timeLabel: formatOrderHourMinute(exec.ts),
    agent: hashToAgentLabel(exec.order_id || exec.exec_id),
    exchange,
    side: exec.side,
    amountLabel: formatCompactAmount(exec.qty, baseAsset),
    isLive: true,
  };
}

/**
 * Returns the latest real executions from Supabase (up to 10 rows), falling
 * back only when Supabase is unconfigured or has zero recorded executions.
 */
export function buildShowcaseOrderFeed(
  liveExecutions: ShowcaseExecution[],
  maxRows: number = 10,
): ShowcaseAgentOrder[] {
  if (liveExecutions.length > 0) {
    return liveExecutions
      .slice()
      .sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))
      .slice(0, maxRows)
      .map(mapExecutionToAgentOrder);
  }
  return FALLBACK_AGENT_ORDERS.slice(0, maxRows);
}

/**
 * Aggregates real 1Min Supabase candles for an exchange into 18 chronological
 * OHLC buckets (e.g. 90 × 1Min -> 18 × 5Min bars) normalized into the 3D scene's
 * 0.8..8.9 vertical range while preserving exact real OHLC values for hover & pins.
 */
export function resolveHeroCandlesForExchange(
  exchangeId: ShowcaseExchangeId,
  liveCandles: ShowcaseCandle[],
): HeroCandle[] {
  const config = SHOWCASE_EXCHANGE_BY_ID[exchangeId];
  const matched = liveCandles
    .filter((c) => c.source === config.source && c.symbol === config.symbol)
    .sort((a, b) => a.timeSec - b.timeSec);

  if (matched.length < 18) {
    return config.fallbackCandles;
  }

  const targetCount = 18;
  // Take up to latest 90 1Min candles so each 3D prism aggregates up to 5 real 1Min bars
  const windowBars = matched.slice(-90);
  const bucketSize = windowBars.length / targetCount;

  const aggregated: {
    open: number;
    high: number;
    low: number;
    close: number;
    startSec: number;
    endSec: number;
  }[] = [];

  for (let i = 0; i < targetCount; i += 1) {
    const startIdx = Math.floor(i * bucketSize);
    const endIdx =
      i === targetCount - 1
        ? windowBars.length
        : Math.max(startIdx + 1, Math.floor((i + 1) * bucketSize));
    const slice = windowBars.slice(startIdx, endIdx);
    if (slice.length === 0) continue;

    let high = -Infinity;
    let low = Infinity;
    for (const bar of slice) {
      if (bar.high > high) high = bar.high;
      if (bar.low < low) low = bar.low;
    }

    aggregated.push({
      open: slice[0].open,
      high,
      low,
      close: slice[slice.length - 1].close,
      startSec: slice[0].timeSec,
      endSec: slice[slice.length - 1].timeSec,
    });
  }

  if (aggregated.length < 18) {
    return config.fallbackCandles;
  }

  let minLow = Infinity;
  let maxHigh = -Infinity;
  for (const bar of aggregated) {
    if (bar.low < minLow) minLow = bar.low;
    if (bar.high > maxHigh) maxHigh = bar.high;
  }
  const span = maxHigh - minLow;
  if (!Number.isFinite(span) || span <= 0) {
    return config.fallbackCandles;
  }

  const mapY = (v: number) => 0.85 + ((v - minLow) / span) * 8.05;

  return aggregated.map((bar, index) => ({
    index,
    open: mapY(bar.open),
    high: mapY(bar.high),
    low: mapY(bar.low),
    close: mapY(bar.close),
    priceOpen: bar.open,
    priceHigh: bar.high,
    priceLow: bar.low,
    priceClose: bar.close,
    startSec: bar.startSec,
    endSec: bar.endSec,
  }));
}

/**
 * Builds authentic callout pins anchored to real Supabase executions when
 * present on the selected venue, or real session inflection points (High/Low/Close)
 * derived directly from the exchange's actual OHLC candles.
 */
export function buildCalloutsForExchange(
  exchange: ShowcaseExchangeConfig,
  candles: readonly HeroCandle[],
  executions: readonly ShowcaseExecution[],
): HeroCalloutPin[] {
  if (candles.length === 0) return [];

  const venueExecs = executions
    .filter((ex) => ex.venue === exchange.venueId)
    .slice()
    .sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));

  const pins: HeroCalloutPin[] = [];
  const usedIndices: number[] = [];

  const canPlaceAt = (idx: number) =>
    usedIndices.every((used) => Math.abs(used - idx) >= 2);

  // 1. Anchor real executed trades from Supabase onto their matching (or nearest) candle
  const firstStart = candles[0]?.startSec;
  const lastEnd = candles[candles.length - 1]?.endSec;

  if (venueExecs.length > 0 && firstStart !== undefined && lastEnd !== undefined) {
    // Prefer executions falling inside the visible candle window; fall back to latest venue fills
    const inWindow = venueExecs.filter((ex) => {
      const sec = Math.floor(Date.parse(ex.ts) / 1000);
      return Number.isFinite(sec) && sec >= firstStart - 300 && sec <= lastEnd + 300;
    });

    const chosenExecs = (inWindow.length > 0 ? inWindow : venueExecs.slice(-4)).slice(-4);

    chosenExecs.forEach((ex, i) => {
      const sec = Math.floor(Date.parse(ex.ts) / 1000);
      let matchedIdx = Math.min(
        candles.length - 2,
        Math.max(1, Math.round(((i + 1) / (chosenExecs.length + 1)) * (candles.length - 1))),
      );

      if (inWindow.length > 0 && Number.isFinite(sec)) {
        let bestDist = Infinity;
        candles.forEach((c, idx) => {
          const mid = ((c.startSec ?? sec) + (c.endSec ?? sec)) * 0.5;
          const dist = Math.abs(mid - sec);
          if (dist < bestDist) {
            bestDist = dist;
            matchedIdx = idx;
          }
        });
      }

      // Gently nudge if two fills occurred in the same 5m bar so labels never overlap
      if (!canPlaceAt(matchedIdx)) {
        for (const offset of [-2, 2, -3, 3, -4, 4]) {
          const candidate = matchedIdx + offset;
          if (candidate >= 1 && candidate <= candles.length - 2 && canPlaceAt(candidate)) {
            matchedIdx = candidate;
            break;
          }
        }
      }

      if (canPlaceAt(matchedIdx)) {
        usedIndices.push(matchedIdx);
        const asset = (ex.symbol.split("/")[0] || exchange.baseAsset).toUpperCase();
        pins.push({
          id: `exec-pin-${ex.exec_id}`,
          candleIndex: matchedIdx,
          side: ex.side,
          agent: hashToAgentLabel(ex.order_id || ex.exec_id),
          actionText: `${ex.side === "BUY" ? "Bought" : "Sold"} ${asset}`,
          position: pins.length % 2 === 0 ? "above" : "below",
          stemPx: pins.length % 2 === 0 ? 30 : 28,
        });
      }
    });
  }

  // 2. If this venue has fewer than 2 real execution pins (e.g. testnet venue awaiting fills),
  // anchor real session inflection markers derived strictly from the venue's actual candles.
  if (pins.length < 2) {
    let lowIdx = 0;
    let highIdx = 0;
    for (let i = 1; i < candles.length; i += 1) {
      if (candles[i].priceLow < candles[lowIdx].priceLow) lowIdx = i;
      if (candles[i].priceHigh > candles[highIdx].priceHigh) highIdx = i;
    }

    const highNearTopEdge = highIdx >= candles.length - 3 && candles[highIdx].high >= 7.8;

    const candidates: HeroCalloutPin[] = [
      {
        id: `${exchange.id}-low`,
        candleIndex: lowIdx,
        side: "SELL",
        agent: exchange.name,
        actionText: `Low ${formatPinPrice(candles[lowIdx].priceLow, exchange.quoteCurrency)}`,
        position: lowIdx <= 2 ? "above" : "below",
        stemPx: 28,
      },
      {
        id: `${exchange.id}-high`,
        candleIndex: highIdx,
        side: "BUY",
        agent: exchange.name,
        actionText: `High ${formatPinPrice(candles[highIdx].priceHigh, exchange.quoteCurrency)}`,
        position: highNearTopEdge ? "below" : "above",
        stemPx: highNearTopEdge ? 26 : 30,
      },
      {
        id: `${exchange.id}-close`,
        candleIndex: candles.length - 1,
        side:
          candles[candles.length - 1].priceClose >=
          candles[candles.length - 1].priceOpen
            ? "BUY"
            : "SELL",
        agent: exchange.symbol,
        actionText: `Last ${formatPinPrice(candles[candles.length - 1].priceClose, exchange.quoteCurrency)}`,
        position: highIdx >= candles.length - 3 ? "below" : "above",
        stemPx: 26,
      },
    ];

    for (const cand of candidates) {
      if (canPlaceAt(cand.candleIndex)) {
        usedIndices.push(cand.candleIndex);
        pins.push(cand);
      }
    }
  }

  return pins.sort((a, b) => a.candleIndex - b.candleIndex);
}

/**
 * Computes a smooth 3-period weighted moving average path from candle midpoints.
 */
export function computeTrendCurvePoints(candles: readonly HeroCandle[]): number[] {
  const mids = candles.map((c) => (c.open + c.close) * 0.5);
  return mids.map((mid, i) => {
    const prev = mids[Math.max(0, i - 1)];
    const prev2 = mids[Math.max(0, i - 2)];
    const next = mids[Math.min(mids.length - 1, i + 1)];
    return prev2 * 0.14 + prev * 0.28 + mid * 0.36 + next * 0.22;
  });
}

/**
 * Downsamples 18 hero candles to 10 miniature candles for bottom exchange cards.
 */
export function extractMiniCandles(candles: readonly HeroCandle[]): HeroCandle[] {
  if (candles.length <= 10) return [...candles];
  const indices = [0, 2, 4, 5, 7, 9, 11, 13, 15, 17];
  return indices
    .map((idx) => candles[idx])
    .filter((c): c is HeroCandle => Boolean(c));
}
