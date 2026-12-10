import type { CandleSource, QuoteCurrency, VenueId } from "@/types/showcase";

export interface VenueMeta {
  id: VenueId;
  label: string;
  displayName: string;
  accountType: string;
  shortCode: "ALP" | "BIN" | "BYB" | "OKX";
  source: CandleSource;
  quoteCurrency: QuoteCurrency;
  symbols: readonly string[];
  accentHex: string;
  chartStrokeHex: string;
  sandboxHostNote: string;
  orderRulesNote: string;
  thinBookAdvisory?: boolean;
}

export const VENUES: readonly VenueMeta[] = [
  {
    id: "alpaca_paper",
    label: "Alpaca Paper",
    displayName: "Alpaca",
    accountType: "Paper USD",
    shortCode: "ALP",
    source: "ALPACA",
    quoteCurrency: "USD",
    symbols: ["BTC/USD", "ETH/USD"],
    accentHex: "#FACC15",
    chartStrokeHex: "#D97706",
    sandboxHostNote: "paper-api.alpaca.markets · Spot Crypto Paper",
    orderRulesNote: "USD quote · MARKET/LIMIT · IOC/GTC crypto spot paper",
  },
  {
    id: "binance_testnet",
    label: "Binance Testnet",
    displayName: "Binance",
    accountType: "Demo USDT",
    shortCode: "BIN",
    source: "BINANCE",
    quoteCurrency: "USDT",
    symbols: ["BTC/USDT", "ETH/USDT"],
    accentHex: "#F59E0B",
    chartStrokeHex: "#EA580C",
    sandboxHostNote: "testnet.binance.vision · Spot Test Network",
    orderRulesNote: "USDT quote · Spot Testnet · Thin-book advisory guarded",
    thinBookAdvisory: true,
  },
  {
    id: "bybit_testnet",
    label: "Bybit Testnet",
    displayName: "Bybit",
    accountType: "Demo USDT",
    shortCode: "BYB",
    source: "BYBIT",
    quoteCurrency: "USDT",
    symbols: ["BTC/USDT", "ETH/USDT"],
    accentHex: "#38BDF8",
    chartStrokeHex: "#0284C7",
    sandboxHostNote: "api-testnet.bybit.com · V5 Spot Testnet",
    orderRulesNote: "USDT quote · V5 Unified Spot Testnet · marketUnit baseCoin",
  },
  {
    id: "okx_demo",
    label: "OKX Demo",
    displayName: "OKX",
    accountType: "Demo USDT",
    shortCode: "OKX",
    source: "OKX",
    quoteCurrency: "USDT",
    symbols: ["BTC/USDT", "ETH/USDT"],
    accentHex: "#A78BFA",
    chartStrokeHex: "#7C3AED",
    sandboxHostNote: "openapi.okx.com · x-simulated-trading: 1",
    orderRulesNote: "USDT quote · x-simulated-trading: 1 · tgtCcy base_ccy",
  },
] as const;

export const VENUE_BY_ID: Record<VenueId, VenueMeta> = Object.fromEntries(
  VENUES.map((v) => [v.id, v]),
) as Record<VenueId, VenueMeta>;

export const SOURCE_TO_VENUE: Record<CandleSource, VenueId> = {
  ALPACA: "alpaca_paper",
  BINANCE: "binance_testnet",
  BYBIT: "bybit_testnet",
  OKX: "okx_demo",
};

export function isValidVenue(value: string): value is VenueId {
  return value in VENUE_BY_ID;
}

export function getVenueSource(venue: VenueId): CandleSource {
  return VENUE_BY_ID[venue].source;
}

export function getVenueSymbols(venue: VenueId): readonly string[] {
  return VENUE_BY_ID[venue].symbols;
}

export function isSymbolValidForVenue(venue: VenueId, symbol: string): boolean {
  return VENUE_BY_ID[venue].symbols.includes(symbol);
}

export function getDefaultSymbolForVenue(venue: VenueId): string {
  return VENUE_BY_ID[venue].symbols[0];
}

export function buildVenueCandleFilter(
  venue: VenueId,
  requestedSymbol?: string,
): { source: CandleSource; symbol: string; timeframe: "1Min" } {
  const meta = VENUE_BY_ID[venue];
  const symbol =
    requestedSymbol && meta.symbols.includes(requestedSymbol)
      ? requestedSymbol
      : meta.symbols[0];

  return {
    source: meta.source,
    symbol,
    timeframe: "1Min",
  };
}

export function splitVenuesByQuoteCurrency(): {
  usdVenues: VenueId[];
  usdtVenues: VenueId[];
} {
  const usdVenues: VenueId[] = [];
  const usdtVenues: VenueId[] = [];

  for (const venue of VENUES) {
    if (venue.quoteCurrency === "USD") {
      usdVenues.push(venue.id);
    } else {
      usdtVenues.push(venue.id);
    }
  }

  return { usdVenues, usdtVenues };
}
