import { describe, expect, it } from "vitest";
import {
  computeCurrencyIsolatedTotals,
  computeNormalizedReturnSeries,
  formatCurrency,
} from "@/lib/format";
import { splitVenuesByQuoteCurrency } from "@/lib/venues";
import type { ShowcaseSnapshot } from "@/types/showcase";

describe("USD vs USDT currency isolation", () => {
  it("keeps alpaca_paper USD strictly separate from CEX USDT venues", () => {
    const { usdVenues, usdtVenues } = splitVenuesByQuoteCurrency();
    expect(usdVenues).toEqual(["alpaca_paper"]);
    expect(usdtVenues).toEqual([
      "binance_testnet",
      "bybit_testnet",
      "okx_demo",
    ]);
  });

  it("never sums USD and USDT balances into a single monetary figure", () => {
    const snapshots: ShowcaseSnapshot[] = [
      {
        ts: "2026-12-10T09:00:00Z",
        venue: "alpaca_paper",
        source: "ALPACA",
        equity: "100500.25",
        cash: "50000.00",
        buying_power: "50000.00",
        unrealized_pnl: "500.25",
      },
      {
        ts: "2026-12-10T09:00:00Z",
        venue: "binance_testnet",
        source: "BINANCE",
        equity: "100100.00",
        cash: "80000.00",
        buying_power: "80000.00",
        unrealized_pnl: "100.00",
      },
      {
        ts: "2026-12-10T09:00:00Z",
        venue: "bybit_testnet",
        source: "BYBIT",
        equity: "100200.50",
        cash: "90000.00",
        buying_power: "90000.00",
        unrealized_pnl: "200.50",
      },
      {
        ts: "2026-12-10T09:00:00Z",
        venue: "okx_demo",
        source: "OKX",
        equity: "99800.25",
        cash: "75000.00",
        buying_power: "75000.00",
        unrealized_pnl: "-199.75",
      },
    ];

    const totals = computeCurrencyIsolatedTotals(snapshots);

    expect(totals.usdBook).not.toBeNull();
    expect(totals.usdBook?.currency).toBe("USD");
    expect(totals.usdBook?.equity).toBeCloseTo(100500.25, 4);
    expect(totals.usdBook?.venueCount).toBe(1);

    expect(totals.usdtBooksCombined).not.toBeNull();
    expect(totals.usdtBooksCombined?.currency).toBe("USDT");
    expect(totals.usdtBooksCombined?.equity).toBeCloseTo(300100.75, 4);
    expect(totals.usdtBooksCombined?.venueCount).toBe(3);

    expect(formatCurrency(totals.usdBook?.equity, "USD")).toBe(
      "$100,500.25 USD",
    );
    expect(formatCurrency(totals.usdtBooksCombined?.equity, "USDT")).toBe(
      "300,100.75 USDT",
    );
  });

  it("normalizes cross-venue equity curves to percentage return and handles zero/empty snapshots", () => {
    expect(computeNormalizedReturnSeries([])).toEqual({
      alpaca_paper: [],
      binance_testnet: [],
      bybit_testnet: [],
      okx_demo: [],
    });

    const snapshots: ShowcaseSnapshot[] = [
      {
        ts: "2026-12-10T08:00:00Z",
        venue: "alpaca_paper",
        source: "ALPACA",
        equity: "0",
        cash: "0",
        buying_power: "0",
        unrealized_pnl: "0",
      },
      {
        ts: "2026-12-10T08:05:00Z",
        venue: "alpaca_paper",
        source: "ALPACA",
        equity: "100000",
        cash: "100000",
        buying_power: "100000",
        unrealized_pnl: "0",
      },
      {
        ts: "2026-12-10T09:00:00Z",
        venue: "alpaca_paper",
        source: "ALPACA",
        equity: "102500",
        cash: "50000",
        buying_power: "50000",
        unrealized_pnl: "2500",
      },
      {
        ts: "2026-12-10T08:05:00Z",
        venue: "binance_testnet",
        source: "BINANCE",
        equity: "10000",
        cash: "10000",
        buying_power: "10000",
        unrealized_pnl: "0",
      },
      {
        ts: "2026-12-10T09:00:00Z",
        venue: "binance_testnet",
        source: "BINANCE",
        equity: "9850",
        cash: "5000",
        buying_power: "5000",
        unrealized_pnl: "-150",
      },
    ];

    const series = computeNormalizedReturnSeries(snapshots);
    expect(series.alpaca_paper).toHaveLength(2);
    expect(series.alpaca_paper[0].pctReturn).toBeCloseTo(0, 6);
    expect(series.alpaca_paper[1].pctReturn).toBeCloseTo(2.5, 6);

    expect(series.binance_testnet).toHaveLength(2);
    expect(series.binance_testnet[1].pctReturn).toBeCloseTo(-1.5, 6);
  });
});
