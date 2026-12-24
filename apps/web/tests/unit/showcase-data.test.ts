import { describe, expect, it } from "vitest";
import {
  buildShowcaseOrderFeed,
  computeTrendCurvePoints,
  extractMiniCandles,
  INITIAL_AGENT_ORDERS,
  mapExecutionToAgentOrder,
  resolveHeroCandlesForExchange,
  SHOWCASE_EXCHANGES,
} from "@/lib/showcase-data";
import type { ShowcaseExecution } from "@/types/showcase";

describe("Batur Trader showcase data & exchange mapping", () => {
  it("exposes all 6 connected showcase exchanges with 18 candles and non-empty callouts", () => {
    expect(SHOWCASE_EXCHANGES.map((e) => e.id)).toEqual([
      "binance",
      "okx",
      "bybit",
      "coinbase",
      "dydx",
      "kraken",
    ]);

    for (const ex of SHOWCASE_EXCHANGES) {
      expect(ex.candles).toHaveLength(18);
      expect(ex.callouts.length).toBeGreaterThanOrEqual(4);
      expect(extractMiniCandles(ex.candles)).toHaveLength(10);
      expect(computeTrendCurvePoints(ex.candles)).toHaveLength(18);
    }
  });

  it("maps live Supabase executions into the 2-line showcase order feed and caps at 10 rows", () => {
    const freshExec: ShowcaseExecution = {
      exec_id: "exec-live-1",
      order_id: "order-live-1",
      venue: "binance_testnet",
      symbol: "BTC/USDT",
      side: "BUY",
      price: "96250.00",
      qty: "0.42",
      fee: "0.0001",
      status: "FILLED",
      ts: new Date().toISOString(),
    };

    const mapped = mapExecutionToAgentOrder(freshExec);
    expect(mapped.exchange).toBe("binance");
    expect(mapped.side).toBe("BUY");
    expect(mapped.amountLabel).toBe("0.42 BTC");
    expect(mapped.agent).toMatch(/^Agent-0[1-9]$/);

    const feed = buildShowcaseOrderFeed([freshExec], 10);
    expect(feed).toHaveLength(10);
    expect(feed[0].id).toBe("live:exec-live-1");
    expect(feed[1].id).toBe(INITIAL_AGENT_ORDERS[0].id);
  });

  it("falls back to curated editorial candles when live candle count is insufficient", () => {
    const candles = resolveHeroCandlesForExchange("binance", []);
    expect(candles).toHaveLength(18);
    expect(candles[0].open).toBeGreaterThan(0);
  });
});
