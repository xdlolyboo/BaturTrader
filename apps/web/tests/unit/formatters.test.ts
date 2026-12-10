import { describe, expect, it } from "vitest";
import { LIVE_TAPE_BUFFER_LIMIT, pushToRingBuffer } from "@/hooks/useLiveShowcaseFeed";
import {
  classifyHeartbeatFreshness,
  formatCurrency,
  formatLatencyMs,
  formatPrice,
  formatQty,
  formatRelativeAge,
  formatSignedPct,
  isThinBookAdvisory,
} from "@/lib/format";
import type { ShowcaseHeartbeat } from "@/types/showcase";

describe("Financial formatters & decimal string precision", () => {
  it("formats USD and USDT values distinctly without losing precision", () => {
    expect(formatCurrency("100420.158", "USD")).toBe("$100,420.16 USD");
    expect(formatCurrency("301284.4", "USDT")).toBe("301,284.40 USDT");
    expect(formatCurrency("-125.5", "USD", { signed: true })).toBe(
      "-$125.50 USD",
    );
    expect(formatCurrency(null, "USD")).toBe("—");
  });

  it("formats prices, quantities, percentages, and latencies", () => {
    expect(formatPrice("97412.5", "USD")).toBe("$97,412.50");
    expect(formatPrice("1.23456", "USDT")).toBe("1.2346 USDT");
    expect(formatQty("0.04250000")).toBe("0.0425");
    expect(formatSignedPct(1.423)).toBe("+1.42%");
    expect(formatSignedPct(-0.351)).toBe("-0.35%");
    expect(formatLatencyMs(142)).toBe("142 ms");
    expect(formatLatencyMs(1540)).toBe("1.54s");
    expect(formatRelativeAge(12_000)).toBe("12s ago");
  });
});

describe("Heartbeat freshness & Binance thin-book advisory", () => {
  const baseTime = Date.parse("2026-12-10T10:00:00Z");

  it("classifies live, stale, offline, paused, and killed heartbeats accurately", () => {
    const liveHb: ShowcaseHeartbeat = {
      service_name: "executor-alpaca",
      venue: "alpaca_paper",
      status: "online",
      ws_connected: true,
      last_bar_age_ms: 4_000,
      updated_at: "2026-12-10T09:59:30Z",
    };
    expect(classifyHeartbeatFreshness(liveHb, baseTime)).toBe("live");

    const staleHb: ShowcaseHeartbeat = {
      ...liveHb,
      updated_at: "2026-12-10T09:57:00Z",
    };
    expect(classifyHeartbeatFreshness(staleHb, baseTime)).toBe("stale");

    const offlineHb: ShowcaseHeartbeat = {
      ...liveHb,
      updated_at: "2026-12-10T09:50:00Z",
    };
    expect(classifyHeartbeatFreshness(offlineHb, baseTime)).toBe("offline");

    expect(
      classifyHeartbeatFreshness({ ...liveHb, status: "paused" }, baseTime),
    ).toBe("paused");
    expect(
      classifyHeartbeatFreshness({ ...liveHb, status: "killed" }, baseTime),
    ).toBe("killed");
    expect(classifyHeartbeatFreshness(undefined, baseTime)).toBe("offline");
  });

  it("flags Binance Testnet thin-book advisory only when WS is connected and bars > 120s old", () => {
    const binanceThin: ShowcaseHeartbeat = {
      service_name: "ingest:binance",
      venue: "binance_testnet",
      status: "online",
      ws_connected: true,
      last_bar_age_ms: 150_000,
      updated_at: "2026-12-10T09:59:50Z",
    };
    expect(isThinBookAdvisory("binance_testnet", binanceThin)).toBe(true);
    expect(isThinBookAdvisory("bybit_testnet", binanceThin)).toBe(false);
    expect(
      isThinBookAdvisory("binance_testnet", {
        ...binanceThin,
        last_bar_age_ms: 30_000,
      }),
    ).toBe(false);
    expect(
      isThinBookAdvisory("binance_testnet", {
        ...binanceThin,
        ws_connected: false,
      }),
    ).toBe(false);
  });

  it("caps live tape ring buffer at 100 items and deduplicates by key", () => {
    let items: { id: string }[] = [];
    for (let i = 0; i < 120; i += 1) {
      items = pushToRingBuffer(items, { id: `item-${i}` }, (x) => x.id);
    }
    expect(items).toHaveLength(LIVE_TAPE_BUFFER_LIMIT);
    expect(items[0].id).toBe("item-119");

    // Re-inserting existing id moves it to the top without growing length
    items = pushToRingBuffer(items, { id: "item-100" }, (x) => x.id);
    expect(items).toHaveLength(LIVE_TAPE_BUFFER_LIMIT);
    expect(items[0].id).toBe("item-100");
  });
});
