import { describe, expect, it } from "vitest";
import {
  buildCalloutsForExchange,
  buildShowcaseOrderFeed,
  computeTrendCurvePoints,
  extractMiniCandles,
  mapExecutionToAgentOrder,
  resolveHeroCandlesForExchange,
  SHOWCASE_EXCHANGE_BY_ID,
  SHOWCASE_EXCHANGES,
} from "@/lib/showcase-data";
import type { ShowcaseCandle, ShowcaseExecution } from "@/types/showcase";

describe("Batur Trader 4-venue real-data showcase mapping", () => {
  it("exposes strictly the 4 real backend exchanges with 18 fallback candles each", () => {
    expect(SHOWCASE_EXCHANGES.map((e) => e.id)).toEqual([
      "alpaca",
      "binance",
      "bybit",
      "okx",
    ]);

    for (const ex of SHOWCASE_EXCHANGES) {
      expect(ex.fallbackCandles).toHaveLength(18);
      expect(extractMiniCandles(ex.fallbackCandles)).toHaveLength(10);
      expect(computeTrendCurvePoints(ex.fallbackCandles)).toHaveLength(18);
    }
  });

  it("maps real Supabase executions directly into the order feed without fabricating extras", () => {
    const realExecs: ShowcaseExecution[] = [
      {
        exec_id: "exec-1",
        order_id: "order-1",
        venue: "alpaca_paper",
        symbol: "ETH/USD",
        side: "BUY",
        price: "1466.8",
        qty: "0.016881526",
        fee: "0",
        status: "FILLED",
        ts: "2026-12-17T16:40:06.935505+00:00",
      },
      {
        exec_id: "exec-2",
        order_id: "order-2",
        venue: "okx_demo",
        symbol: "BTC/USDT",
        side: "SELL",
        price: "46120.5",
        qty: "0.0025",
        fee: "0.01",
        status: "FILLED",
        ts: "2026-12-17T16:45:00+00:00",
      },
    ];

    const mapped = mapExecutionToAgentOrder(realExecs[0]);
    expect(mapped.exchange).toBe("alpaca");
    expect(mapped.side).toBe("BUY");
    expect(mapped.timeLabel).toBe("16:40");
    expect(mapped.amountLabel).toBe("0.0169 ETH");

    const feed = buildShowcaseOrderFeed(realExecs, 10);
    expect(feed).toHaveLength(2);
    expect(feed[0].id).toBe("exec:exec-2");
    expect(feed[1].id).toBe("exec:exec-1");
  });

  it("aggregates real 1Min Supabase candles into 18 normalized bars and anchors real execution pins", () => {
    const startSec = 1797520000;
    const realCandles: ShowcaseCandle[] = Array.from({ length: 36 }, (_, i) => {
      const base = 45000 + i * 25;
      return {
        ts: new Date((startSec + i * 60) * 1000).toISOString(),
        timeSec: startSec + i * 60,
        symbol: "BTC/USD",
        source: "ALPACA",
        open: base,
        high: base + 40,
        low: base - 20,
        close: base + 20,
        volume: 1.5,
      };
    });

    const heroBars = resolveHeroCandlesForExchange("alpaca", realCandles);
    expect(heroBars).toHaveLength(18);
    expect(heroBars[0].priceOpen).toBe(45000);
    expect(heroBars[17].priceClose).toBe(45000 + 35 * 25 + 20);

    const execs: ShowcaseExecution[] = [
      {
        exec_id: "exec-win-1",
        order_id: "ord-win-1",
        venue: "alpaca_paper",
        symbol: "BTC/USD",
        side: "BUY",
        price: "45250",
        qty: "0.001",
        fee: "0",
        status: "FILLED",
        ts: new Date((startSec + 10 * 60) * 1000).toISOString(),
      },
      {
        exec_id: "exec-win-2",
        order_id: "ord-win-2",
        venue: "alpaca_paper",
        symbol: "BTC/USD",
        side: "SELL",
        price: "45600",
        qty: "0.001",
        fee: "0",
        status: "FILLED",
        ts: new Date((startSec + 24 * 60) * 1000).toISOString(),
      },
    ];

    const callouts = buildCalloutsForExchange(
      SHOWCASE_EXCHANGE_BY_ID.alpaca,
      heroBars,
      execs,
    );
    expect(callouts.some((p) => p.actionText === "Bought BTC")).toBe(true);
    expect(callouts.some((p) => p.actionText === "Sold BTC")).toBe(true);
  });
});
