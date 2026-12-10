import { describe, expect, it } from "vitest";
import {
  buildVenueCandleFilter,
  getVenueSource,
  getVenueSymbols,
  isSymbolValidForVenue,
  isValidVenue,
  SOURCE_TO_VENUE,
} from "@/lib/venues";

describe("Strict 1:1 venue-to-source candle & symbol scoping", () => {
  it("binds alpaca_paper exclusively to ALPACA and USD pairs", () => {
    expect(getVenueSource("alpaca_paper")).toBe("ALPACA");
    expect(getVenueSymbols("alpaca_paper")).toEqual(["BTC/USD", "ETH/USD"]);
    expect(isSymbolValidForVenue("alpaca_paper", "BTC/USD")).toBe(true);
    expect(isSymbolValidForVenue("alpaca_paper", "BTC/USDT")).toBe(false);

    expect(buildVenueCandleFilter("alpaca_paper", "ETH/USD")).toEqual({
      source: "ALPACA",
      symbol: "ETH/USD",
      timeframe: "1Min",
    });

    // Rejects cross-venue USDT symbol and falls back to Alpaca's BTC/USD
    expect(buildVenueCandleFilter("alpaca_paper", "BTC/USDT")).toEqual({
      source: "ALPACA",
      symbol: "BTC/USD",
      timeframe: "1Min",
    });
  });

  it("binds CEX testnet venues exclusively to their matching source and USDT pairs", () => {
    const cases = [
      { venue: "binance_testnet" as const, source: "BINANCE" as const },
      { venue: "bybit_testnet" as const, source: "BYBIT" as const },
      { venue: "okx_demo" as const, source: "OKX" as const },
    ];

    for (const c of cases) {
      expect(getVenueSource(c.venue)).toBe(c.source);
      expect(getVenueSymbols(c.venue)).toEqual(["BTC/USDT", "ETH/USDT"]);
      expect(SOURCE_TO_VENUE[c.source]).toBe(c.venue);

      expect(buildVenueCandleFilter(c.venue, "ETH/USDT")).toEqual({
        source: c.source,
        symbol: "ETH/USDT",
        timeframe: "1Min",
      });

      // Rejects Alpaca USD symbol on CEX venues
      expect(buildVenueCandleFilter(c.venue, "BTC/USD")).toEqual({
        source: c.source,
        symbol: "BTC/USDT",
        timeframe: "1Min",
      });
    }
  });

  it("rejects unknown venue slugs", () => {
    expect(isValidVenue("alpaca_paper")).toBe(true);
    expect(isValidVenue("kraken_live")).toBe(false);
    expect(isValidVenue("")).toBe(false);
  });
});
