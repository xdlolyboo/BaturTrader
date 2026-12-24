import { formatQty, parseDecimal } from "@/lib/format";
import type {
  CandleSource,
  ShowcaseCandle,
  ShowcaseExecution,
  VenueId,
} from "@/types/showcase";

export type ShowcaseExchangeId =
  | "binance"
  | "okx"
  | "bybit"
  | "coinbase"
  | "dydx"
  | "kraken";

export interface HeroCandle {
  index: number;
  open: number;
  high: number;
  low: number;
  close: number;
  /** Display reference price for subtle hover readout */
  priceOpen: number;
  priceHigh: number;
  priceLow: number;
  priceClose: number;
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
  name: string;
  pairLabel: string;
  symbol: string;
  baseAsset: string;
  referencePrice: number;
  priceScale: number;
  supabaseSource?: CandleSource;
  supabaseVenue?: VenueId;
  candles: HeroCandle[];
  callouts: HeroCalloutPin[];
}

export interface ShowcaseAgentOrder {
  id: string;
  timeLabel: string;
  agent: string;
  exchange: ShowcaseExchangeId;
  side: "BUY" | "SELL";
  amountLabel: string;
  isLive?: boolean;
}

/**
 * Raw normalized OHLC profiles (0..10 vertical domain) crafted for clean,
 * architectural 3D isometric silhouettes across all 6 connected exchanges.
 */
type RawBar = readonly [open: number, high: number, low: number, close: number];

function buildCandles(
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

// Sculpted to mirror the editorial wave: steady rise -> crisp mid pullback -> recovery -> peak ascent
const BINANCE_BARS: readonly RawBar[] = [
  [0.7, 3.3, 0.25, 2.45],
  [2.35, 3.45, 1.15, 1.68],
  [1.75, 4.0, 1.3, 3.28],
  [3.25, 4.9, 2.65, 4.25],
  [4.2, 5.65, 3.5, 5.05],
  [5.15, 5.85, 2.25, 3.05],
  [3.02, 4.05, 1.6, 2.25],
  [2.1, 3.85, 1.45, 3.1],
  [2.6, 3.25, 0.75, 1.38],
  [1.45, 3.5, 1.0, 2.82],
  [2.78, 4.65, 2.25, 3.88],
  [3.85, 6.25, 3.3, 5.6],
  [5.55, 7.65, 4.95, 7.05],
  [6.95, 7.6, 4.8, 5.55],
  [5.6, 6.45, 3.85, 4.55],
  [4.5, 5.9, 3.7, 5.25],
  [5.22, 7.85, 4.6, 7.15],
  [7.1, 9.35, 6.35, 8.75],
];

const OKX_BARS: readonly RawBar[] = [
  [1.2, 3.4, 0.7, 2.85],
  [2.8, 4.85, 2.2, 4.25],
  [4.2, 5.1, 2.55, 3.15],
  [3.18, 5.45, 2.75, 4.92],
  [4.88, 6.55, 4.15, 5.95],
  [5.9, 6.65, 3.65, 4.28],
  [4.3, 4.95, 2.15, 2.85],
  [2.9, 4.9, 2.4, 4.32],
  [4.28, 6.15, 3.75, 5.55],
  [5.5, 6.2, 3.85, 4.42],
  [4.45, 6.85, 3.95, 6.28],
  [6.25, 7.85, 5.55, 7.22],
  [7.18, 7.9, 5.2, 5.88],
  [5.92, 7.85, 5.3, 7.3],
  [7.25, 8.55, 6.5, 7.95],
  [7.9, 8.45, 5.95, 6.62],
  [6.65, 8.65, 6.15, 8.05],
  [8.0, 9.35, 7.25, 8.8],
];

const BYBIT_BARS: readonly RawBar[] = [
  [2.6, 4.2, 1.8, 3.65],
  [3.6, 5.55, 3.0, 4.95],
  [4.9, 5.5, 2.95, 3.55],
  [3.58, 4.2, 1.35, 2.05],
  [2.1, 4.15, 1.65, 3.62],
  [3.6, 5.8, 3.05, 5.25],
  [5.22, 6.95, 4.6, 6.38],
  [6.32, 6.9, 4.05, 4.72],
  [4.75, 5.45, 2.65, 3.35],
  [3.4, 5.65, 2.95, 5.1],
  [5.08, 7.15, 4.55, 6.58],
  [6.55, 7.2, 4.75, 5.32],
  [5.35, 7.55, 4.85, 7.0],
  [6.95, 8.55, 6.3, 7.92],
  [7.88, 8.5, 5.8, 6.48],
  [6.5, 7.95, 5.9, 7.45],
  [7.42, 8.95, 6.8, 8.38],
  [8.35, 9.4, 7.55, 8.85],
];

const COINBASE_BARS: readonly RawBar[] = [
  [0.9, 3.1, 0.45, 2.52],
  [2.5, 4.25, 2.0, 3.68],
  [3.65, 5.35, 3.1, 4.78],
  [4.72, 5.45, 2.95, 3.58],
  [3.6, 5.5, 3.05, 4.98],
  [4.95, 6.45, 4.35, 5.88],
  [5.85, 6.4, 3.75, 4.35],
  [4.38, 5.15, 2.35, 3.02],
  [3.05, 5.25, 2.6, 4.72],
  [4.7, 6.4, 4.15, 5.85],
  [5.8, 6.5, 4.25, 4.88],
  [4.9, 6.95, 4.4, 6.42],
  [6.4, 7.85, 5.8, 7.3],
  [7.25, 7.9, 5.45, 6.12],
  [6.15, 7.95, 5.65, 7.48],
  [7.45, 8.65, 6.85, 8.08],
  [8.02, 8.6, 6.35, 7.05],
  [7.08, 9.2, 6.65, 8.68],
];

const DYDX_BARS: readonly RawBar[] = [
  [3.8, 4.8, 2.0, 2.65],
  [2.68, 4.35, 2.15, 3.82],
  [3.8, 5.55, 3.2, 4.98],
  [4.95, 5.75, 3.15, 3.78],
  [3.82, 4.45, 1.55, 2.25],
  [2.28, 4.1, 1.75, 3.55],
  [3.52, 5.65, 3.0, 5.08],
  [5.05, 6.75, 4.4, 6.18],
  [6.12, 6.8, 4.05, 4.72],
  [4.75, 6.75, 4.2, 6.22],
  [6.2, 7.65, 5.55, 7.08],
  [7.02, 7.6, 4.85, 5.52],
  [5.55, 7.15, 5.0, 6.62],
  [6.6, 8.2, 6.05, 7.62],
  [7.58, 8.2, 5.65, 6.32],
  [6.35, 8.25, 5.85, 7.75],
  [7.72, 8.95, 7.05, 8.38],
  [8.35, 9.35, 7.55, 8.82],
];

const KRAKEN_BARS: readonly RawBar[] = [
  [0.85, 2.95, 0.4, 2.38],
  [2.35, 4.15, 1.85, 3.55],
  [3.52, 4.25, 1.95, 2.55],
  [2.58, 4.75, 2.1, 4.2],
  [4.18, 5.8, 3.6, 5.22],
  [5.18, 5.85, 3.15, 3.78],
  [3.8, 5.45, 3.25, 4.92],
  [4.9, 6.45, 4.3, 5.92],
  [5.88, 6.5, 4.05, 4.65],
  [4.68, 5.35, 2.75, 3.45],
  [3.48, 5.85, 3.0, 5.32],
  [5.3, 7.05, 4.75, 6.5],
  [6.45, 7.1, 4.85, 5.48],
  [5.5, 7.45, 5.0, 6.92],
  [6.9, 8.3, 6.25, 7.75],
  [7.7, 8.35, 5.95, 6.62],
  [6.65, 8.65, 6.15, 8.12],
  [8.1, 9.3, 7.35, 8.75],
];

export const SHOWCASE_EXCHANGES: readonly ShowcaseExchangeConfig[] = [
  {
    id: "binance",
    name: "BINANCE",
    pairLabel: "Live BTC Chart",
    symbol: "BTC/USDT",
    baseAsset: "BTC",
    referencePrice: 94200,
    priceScale: 420,
    supabaseSource: "BINANCE",
    supabaseVenue: "binance_testnet",
    candles: buildCandles(BINANCE_BARS, 94200, 420),
    callouts: [
      {
        id: "bin-1",
        candleIndex: 2,
        side: "BUY",
        agent: "Agent-02",
        actionText: "Bought BTC",
        position: "above",
        stemPx: 28,
      },
      {
        id: "bin-2",
        candleIndex: 5,
        side: "SELL",
        agent: "Agent-04",
        actionText: "Sold SOL",
        position: "above",
        stemPx: 36,
      },
      {
        id: "bin-3",
        candleIndex: 9,
        side: "BUY",
        agent: "Agent-03",
        actionText: "Bought ETH",
        position: "below",
        stemPx: 28,
      },
      {
        id: "bin-4",
        candleIndex: 12,
        side: "BUY",
        agent: "Agent-02",
        actionText: "Bought BTC",
        position: "above",
        stemPx: 30,
      },
      {
        id: "bin-5",
        candleIndex: 14,
        side: "BUY",
        agent: "Agent-01",
        actionText: "Bought BTC",
        position: "below",
        stemPx: 26,
      },
    ],
  },
  {
    id: "okx",
    name: "OKX",
    pairLabel: "Live ETH Chart",
    symbol: "ETH/USDT",
    baseAsset: "ETH",
    referencePrice: 3280,
    priceScale: 34,
    supabaseSource: "OKX",
    supabaseVenue: "okx_demo",
    candles: buildCandles(OKX_BARS, 3280, 34),
    callouts: [
      {
        id: "okx-1",
        candleIndex: 3,
        side: "BUY",
        agent: "Agent-03",
        actionText: "Bought ETH",
        position: "above",
        stemPx: 28,
      },
      {
        id: "okx-2",
        candleIndex: 6,
        side: "SELL",
        agent: "Agent-06",
        actionText: "Sold ETH",
        position: "below",
        stemPx: 26,
      },
      {
        id: "okx-3",
        candleIndex: 11,
        side: "BUY",
        agent: "Agent-02",
        actionText: "Bought ETH",
        position: "above",
        stemPx: 28,
      },
      {
        id: "okx-4",
        candleIndex: 15,
        side: "SELL",
        agent: "Agent-03",
        actionText: "Sold ETH",
        position: "below",
        stemPx: 28,
      },
    ],
  },
  {
    id: "bybit",
    name: "BYBIT",
    pairLabel: "Live SOL Chart",
    symbol: "SOL/USDT",
    baseAsset: "SOL",
    referencePrice: 184,
    priceScale: 3.4,
    supabaseSource: "BYBIT",
    supabaseVenue: "bybit_testnet",
    candles: buildCandles(BYBIT_BARS, 184, 3.4),
    callouts: [
      {
        id: "byb-1",
        candleIndex: 3,
        side: "SELL",
        agent: "Agent-04",
        actionText: "Sold SOL",
        position: "below",
        stemPx: 26,
      },
      {
        id: "byb-2",
        candleIndex: 6,
        side: "BUY",
        agent: "Agent-05",
        actionText: "Bought SOL",
        position: "above",
        stemPx: 28,
      },
      {
        id: "byb-3",
        candleIndex: 10,
        side: "BUY",
        agent: "Agent-04",
        actionText: "Bought SOL",
        position: "above",
        stemPx: 28,
      },
      {
        id: "byb-4",
        candleIndex: 14,
        side: "SELL",
        agent: "Agent-07",
        actionText: "Sold AVAX",
        position: "below",
        stemPx: 28,
      },
    ],
  },
  {
    id: "coinbase",
    name: "COINBASE",
    pairLabel: "Live BTC Chart",
    symbol: "BTC/USD",
    baseAsset: "BTC",
    referencePrice: 94250,
    priceScale: 410,
    supabaseSource: "ALPACA",
    supabaseVenue: "alpaca_paper",
    candles: buildCandles(COINBASE_BARS, 94250, 410),
    callouts: [
      {
        id: "cb-1",
        candleIndex: 2,
        side: "BUY",
        agent: "Agent-01",
        actionText: "Bought BTC",
        position: "above",
        stemPx: 28,
      },
      {
        id: "cb-2",
        candleIndex: 7,
        side: "SELL",
        agent: "Agent-08",
        actionText: "Sold BTC",
        position: "below",
        stemPx: 26,
      },
      {
        id: "cb-3",
        candleIndex: 12,
        side: "BUY",
        agent: "Agent-01",
        actionText: "Bought BTC",
        position: "above",
        stemPx: 28,
      },
      {
        id: "cb-4",
        candleIndex: 16,
        side: "SELL",
        agent: "Agent-02",
        actionText: "Sold BTC",
        position: "below",
        stemPx: 26,
      },
    ],
  },
  {
    id: "dydx",
    name: "DYDX",
    pairLabel: "Live ARB Chart",
    symbol: "ARB/USD",
    baseAsset: "ARB",
    referencePrice: 1.02,
    priceScale: 0.032,
    candles: buildCandles(DYDX_BARS, 1.02, 0.032),
    callouts: [
      {
        id: "dydx-1",
        candleIndex: 4,
        side: "SELL",
        agent: "Agent-04",
        actionText: "Sold ARB",
        position: "below",
        stemPx: 26,
      },
      {
        id: "dydx-2",
        candleIndex: 7,
        side: "BUY",
        agent: "Agent-09",
        actionText: "Bought ARB",
        position: "above",
        stemPx: 28,
      },
      {
        id: "dydx-3",
        candleIndex: 11,
        side: "SELL",
        agent: "Agent-04",
        actionText: "Sold ARB",
        position: "above",
        stemPx: 28,
      },
      {
        id: "dydx-4",
        candleIndex: 15,
        side: "BUY",
        agent: "Agent-05",
        actionText: "Bought ARB",
        position: "below",
        stemPx: 26,
      },
    ],
  },
  {
    id: "kraken",
    name: "KRAKEN",
    pairLabel: "Live LINK Chart",
    symbol: "LINK/USD",
    baseAsset: "LINK",
    referencePrice: 19.4,
    priceScale: 0.48,
    candles: buildCandles(KRAKEN_BARS, 19.4, 0.48),
    callouts: [
      {
        id: "krk-1",
        candleIndex: 4,
        side: "BUY",
        agent: "Agent-04",
        actionText: "Bought LINK",
        position: "above",
        stemPx: 28,
      },
      {
        id: "krk-2",
        candleIndex: 9,
        side: "SELL",
        agent: "Agent-07",
        actionText: "Sold LINK",
        position: "below",
        stemPx: 26,
      },
      {
        id: "krk-3",
        candleIndex: 14,
        side: "BUY",
        agent: "Agent-04",
        actionText: "Bought LINK",
        position: "above",
        stemPx: 28,
      },
      {
        id: "krk-4",
        candleIndex: 15,
        side: "SELL",
        agent: "Agent-06",
        actionText: "Sold LINK",
        position: "below",
        stemPx: 28,
      },
    ],
  },
];

export const SHOWCASE_EXCHANGE_BY_ID: Record<
  ShowcaseExchangeId,
  ShowcaseExchangeConfig
> = Object.fromEntries(
  SHOWCASE_EXCHANGES.map((item) => [item.id, item]),
) as Record<ShowcaseExchangeId, ShowcaseExchangeConfig>;

export const INITIAL_AGENT_ORDERS: readonly ShowcaseAgentOrder[] = [
  {
    id: "seed-1",
    timeLabel: "10:44",
    agent: "Agent-02",
    exchange: "binance",
    side: "BUY",
    amountLabel: "0.42 BTC",
  },
  {
    id: "seed-2",
    timeLabel: "10:42",
    agent: "Agent-04",
    exchange: "bybit",
    side: "BUY",
    amountLabel: "120 SOL",
  },
  {
    id: "seed-3",
    timeLabel: "10:40",
    agent: "Agent-03",
    exchange: "okx",
    side: "SELL",
    amountLabel: "5.2 ETH",
  },
  {
    id: "seed-4",
    timeLabel: "10:38",
    agent: "Agent-06",
    exchange: "binance",
    side: "SELL",
    amountLabel: "35 BNB",
  },
  {
    id: "seed-5",
    timeLabel: "10:36",
    agent: "Agent-01",
    exchange: "coinbase",
    side: "BUY",
    amountLabel: "0.15 BTC",
  },
  {
    id: "seed-6",
    timeLabel: "10:33",
    agent: "Agent-04",
    exchange: "dydx",
    side: "SELL",
    amountLabel: "15,000 ARB",
  },
  {
    id: "seed-7",
    timeLabel: "10:31",
    agent: "Agent-02",
    exchange: "okx",
    side: "BUY",
    amountLabel: "4.0 ETH",
  },
  {
    id: "seed-8",
    timeLabel: "10:28",
    agent: "Agent-05",
    exchange: "bybit",
    side: "BUY",
    amountLabel: "450 AVAX",
  },
  {
    id: "seed-9",
    timeLabel: "10:25",
    agent: "Agent-03",
    exchange: "binance",
    side: "SELL",
    amountLabel: "80 SOL",
  },
  {
    id: "seed-10",
    timeLabel: "10:22",
    agent: "Agent-04",
    exchange: "kraken",
    side: "BUY",
    amountLabel: "780 LINK",
  },
];

export const VENUE_TO_SHOWCASE_EXCHANGE: Record<VenueId, ShowcaseExchangeId> = {
  binance_testnet: "binance",
  okx_demo: "okx",
  bybit_testnet: "bybit",
  alpaca_paper: "coinbase",
};

function hashToAgentLabel(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  const num = (hash % 9) + 1;
  return `Agent-0${num}`;
}

export function formatOrderHourMinute(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "--:--";
  return date.toISOString().slice(11, 16);
}

/**
 * Converts a real Supabase public execution row into the minimal
 * 2-line showcase agent order format.
 */
export function mapExecutionToAgentOrder(
  exec: ShowcaseExecution,
): ShowcaseAgentOrder {
  const exchange = VENUE_TO_SHOWCASE_EXCHANGE[exec.venue] ?? "binance";
  const baseAsset = (exec.symbol.split("/")[0] || "BTC").toUpperCase();
  const parsedQty = parseDecimal(exec.qty);
  const qtyText =
    parsedQty !== null
      ? parsedQty >= 100
        ? new Intl.NumberFormat("en-US", {
            maximumFractionDigits: 1,
          }).format(parsedQty)
        : formatQty(parsedQty)
      : exec.qty;

  return {
    id: `live:${exec.exec_id}`,
    timeLabel: formatOrderHourMinute(exec.ts),
    agent: hashToAgentLabel(exec.order_id || exec.exec_id),
    exchange,
    side: exec.side,
    amountLabel: `${qtyText} ${baseAsset}`,
    isLive: true,
  };
}

/**
 * Merges real live Supabase executions (when recent & available) at the top
 * of the 10-order feed, always guaranteeing exactly 10 clean showcase rows.
 */
export function buildShowcaseOrderFeed(
  liveExecutions: ShowcaseExecution[],
  maxRows: number = 10,
): ShowcaseAgentOrder[] {
  const nowMs = Date.now();
  const recentThresholdMs = 24 * 60 * 60 * 1000;

  // Only prioritize genuinely fresh executions (<24h) so paused demo windows
  // never display week-old timestamps alongside a live stream.
  const freshLive = liveExecutions
    .filter((ex) => {
      const ts = Date.parse(ex.ts);
      return Number.isFinite(ts) && nowMs - ts <= recentThresholdMs;
    })
    .slice(0, maxRows)
    .map(mapExecutionToAgentOrder);

  return [...freshLive, ...INITIAL_AGENT_ORDERS].slice(0, maxRows);
}

/**
 * If an exchange has >= 18 live Supabase candles in the last 24h, normalizes
 * the latest 18 bars into the clean 0..9.2 vertical space for the 3D scene;
 * otherwise returns the curated editorial candlestick sculpture.
 */
export function resolveHeroCandlesForExchange(
  exchangeId: ShowcaseExchangeId,
  liveCandles: ShowcaseCandle[],
): HeroCandle[] {
  const config = SHOWCASE_EXCHANGE_BY_ID[exchangeId];
  if (!config.supabaseSource || liveCandles.length < 18) {
    return config.candles;
  }

  const matched = liveCandles
    .filter((c) => c.source === config.supabaseSource)
    .sort((a, b) => a.timeSec - b.timeSec);

  if (matched.length < 18) {
    return config.candles;
  }

  const windowBars = matched.slice(-18);
  let minLow = Infinity;
  let maxHigh = -Infinity;
  for (const bar of windowBars) {
    if (bar.low < minLow) minLow = bar.low;
    if (bar.high > maxHigh) maxHigh = bar.high;
  }
  const span = maxHigh - minLow;
  if (!Number.isFinite(span) || span <= 0) {
    return config.candles;
  }

  // Normalize into 0.9 .. 8.8 so candles always sit elegantly above the 3D grid
  const mapY = (v: number) => 0.9 + ((v - minLow) / span) * 7.9;

  return windowBars.map((bar, index) => ({
    index,
    open: mapY(bar.open),
    high: mapY(bar.high),
    low: mapY(bar.low),
    close: mapY(bar.close),
    priceOpen: bar.open,
    priceHigh: bar.high,
    priceLow: bar.low,
    priceClose: bar.close,
  }));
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
