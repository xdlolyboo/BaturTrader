import type { SupabaseClient } from "@supabase/supabase-js";
import { createPublicServerClient } from "@/lib/supabase/server";
import { buildVenueCandleFilter, getVenueSymbols, VENUES } from "@/lib/venues";
import type {
  CandleSource,
  HeartbeatStatus,
  InitialShowcaseState,
  OrderSide,
  ShowcaseCandle,
  ShowcaseExecution,
  ShowcaseHeartbeat,
  ShowcaseOrder,
  ShowcaseSnapshot,
  VenueDeepDiveState,
  VenueId,
} from "@/types/showcase";

const CANDLE_COLUMNS =
  "ts, symbol, source, open, high, low, close, volume" as const;
const ORDER_COLUMNS =
  "order_id, client_order_id, venue, symbol, side, order_type, qty, notional, price, time_in_force, status, reject_reason, created_at, updated_at" as const;
const EXECUTION_COLUMNS =
  "exec_id, order_id, venue, price, qty, fee, ts, orders(symbol, side, status)" as const;
const SNAPSHOT_COLUMNS =
  "ts, venue, source, equity, cash, buying_power, unrealized_pnl" as const;
const HEARTBEAT_COLUMNS =
  "service_name, venue, status, ws_connected, last_bar_age_ms, updated_at" as const;

export function mapCandleRow(row: Record<string, unknown>): ShowcaseCandle | null {
  if (!row?.ts || !row?.symbol || !row?.source) return null;
  const ts = String(row.ts);
  const timeSec = Math.floor(Date.parse(ts) / 1000);
  if (!Number.isFinite(timeSec)) return null;

  return {
    ts,
    timeSec,
    symbol: String(row.symbol),
    source: String(row.source) as CandleSource,
    open: Number(row.open),
    high: Number(row.high),
    low: Number(row.low),
    close: Number(row.close),
    volume: Number(row.volume ?? 0),
  };
}

export function mapOrderRow(row: Record<string, unknown>): ShowcaseOrder | null {
  if (!row?.order_id || !row?.venue || !row?.symbol) return null;
  return {
    order_id: String(row.order_id),
    client_order_id: String(row.client_order_id ?? ""),
    venue: String(row.venue) as VenueId,
    symbol: String(row.symbol),
    side: (String(row.side ?? "BUY").toUpperCase() === "SELL"
      ? "SELL"
      : "BUY") as OrderSide,
    order_type:
      String(row.order_type ?? "MARKET").toUpperCase() === "LIMIT"
        ? "LIMIT"
        : "MARKET",
    qty: row.qty !== null && row.qty !== undefined ? String(row.qty) : null,
    notional:
      row.notional !== null && row.notional !== undefined
        ? String(row.notional)
        : null,
    price:
      row.price !== null && row.price !== undefined ? String(row.price) : null,
    time_in_force: String(row.time_in_force ?? "GTC"),
    status: String(row.status ?? "NEW"),
    reject_reason:
      row.reject_reason !== null && row.reject_reason !== undefined
        ? String(row.reject_reason)
        : null,
    created_at: String(row.created_at ?? ""),
    updated_at: String(row.updated_at ?? row.created_at ?? ""),
  };
}

export function mapExecutionRow(
  row: Record<string, unknown>,
): ShowcaseExecution | null {
  if (!row?.exec_id || !row?.order_id || !row?.venue) return null;
  const rawOrder = row.orders;
  const orderRel = Array.isArray(rawOrder)
    ? (rawOrder[0] as Record<string, unknown> | undefined)
    : (rawOrder as Record<string, unknown> | null | undefined);

  const symbol = String(row.symbol ?? orderRel?.symbol ?? "");
  const sideRaw = String(row.side ?? orderRel?.side ?? "BUY").toUpperCase();
  const status = String(orderRel?.status ?? row.status ?? "FILLED");

  return {
    exec_id: String(row.exec_id),
    order_id: String(row.order_id),
    venue: String(row.venue) as VenueId,
    symbol,
    side: (sideRaw === "SELL" ? "SELL" : "BUY") as OrderSide,
    price: String(row.price ?? "0"),
    qty: String(row.qty ?? "0"),
    fee: String(row.fee ?? "0"),
    status,
    ts: String(row.ts ?? ""),
  };
}

export function mapSnapshotRow(
  row: Record<string, unknown>,
): ShowcaseSnapshot | null {
  if (!row?.ts || !row?.venue || !row?.source) return null;
  return {
    ts: String(row.ts),
    venue: String(row.venue) as VenueId,
    source: String(row.source) as CandleSource,
    equity: String(row.equity ?? "0"),
    cash: String(row.cash ?? "0"),
    buying_power: String(row.buying_power ?? "0"),
    unrealized_pnl: String(row.unrealized_pnl ?? "0"),
  };
}

export function mapHeartbeatRow(
  row: Record<string, unknown>,
): ShowcaseHeartbeat | null {
  if (!row?.service_name) return null;
  return {
    service_name: String(row.service_name),
    venue: row.venue ? (String(row.venue) as VenueId) : null,
    status: String(row.status ?? "standby") as HeartbeatStatus,
    ws_connected: Boolean(row.ws_connected),
    last_bar_age_ms:
      row.last_bar_age_ms !== null && row.last_bar_age_ms !== undefined
        ? Number(row.last_bar_age_ms)
        : null,
    updated_at: String(row.updated_at ?? new Date().toISOString()),
  };
}

function emptyInitialState(): InitialShowcaseState {
  return {
    configured: false,
    candles: [],
    executions: [],
    orders: [],
    snapshots: [],
    heartbeats: [],
    loadedAt: new Date().toISOString(),
  };
}

export async function loadInitialShowcaseState(): Promise<InitialShowcaseState> {
  const supabase = createPublicServerClient();
  if (!supabase) return emptyInitialState();

  const since24h = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();

  try {
    const [candlesRes, execsRes, ordersRes, snapshotsRes, heartbeatsRes] =
      await Promise.all([
        supabase
          .from("market_candles")
          .select(CANDLE_COLUMNS)
          .eq("timeframe", "1Min")
          .gte("ts", since24h)
          .order("ts", { ascending: false })
          .limit(3200),
        supabase
          .from("executions")
          .select(EXECUTION_COLUMNS)
          .order("ts", { ascending: false })
          .limit(100),
        supabase
          .from("orders")
          .select(ORDER_COLUMNS)
          .gte("created_at", since24h)
          .order("created_at", { ascending: false })
          .limit(200),
        supabase
          .from("portfolio_snapshots")
          .select(SNAPSHOT_COLUMNS)
          .gte("ts", since24h)
          .order("ts", { ascending: true })
          .limit(1200),
        supabase.from("showcase_heartbeats").select(HEARTBEAT_COLUMNS),
      ]);

    const candles = (candlesRes.data ?? [])
      .map((r) => mapCandleRow(r as Record<string, unknown>))
      .filter((c): c is ShowcaseCandle => c !== null)
      .reverse();

    // If any venue's primary showcase pair has fewer than 18 bars in the last 24h
    // (e.g. between scheduled Hobby sessions), fetch its latest 90 real 1Min bars
    // so every exchange card and the 3D hero chart always render real market data.
    const primaryPairs: readonly { source: CandleSource; symbol: string }[] = [
      { source: "ALPACA", symbol: "BTC/USD" },
      { source: "BINANCE", symbol: "BTC/USDT" },
      { source: "BYBIT", symbol: "BTC/USDT" },
      { source: "OKX", symbol: "ETH/USDT" },
    ];

    const missingCandlePairs = primaryPairs.filter(
      ({ source, symbol }) =>
        candles.filter((c) => c.source === source && c.symbol === symbol)
          .length < 18,
    );

    if (missingCandlePairs.length > 0) {
      const fallbackCandleResults = await Promise.all(
        missingCandlePairs.map(({ source, symbol }) =>
          supabase
            .from("market_candles")
            .select(CANDLE_COLUMNS)
            .eq("source", source)
            .eq("symbol", symbol)
            .eq("timeframe", "1Min")
            .order("ts", { ascending: false })
            .limit(90),
        ),
      );

      const dedupMap = new Map<string, ShowcaseCandle>();
      for (const c of candles) {
        dedupMap.set(`${c.source}:${c.symbol}:${c.timeSec}`, c);
      }
      for (const res of fallbackCandleResults) {
        const rows = (res.data ?? [])
          .map((r) => mapCandleRow(r as Record<string, unknown>))
          .filter((c): c is ShowcaseCandle => c !== null);
        for (const c of rows) {
          dedupMap.set(`${c.source}:${c.symbol}:${c.timeSec}`, c);
        }
      }
      candles.length = 0;
      candles.push(
        ...Array.from(dedupMap.values()).sort((a, b) => a.timeSec - b.timeSec),
      );
    }

    const executions = (execsRes.data ?? [])
      .map((r) => mapExecutionRow(r as Record<string, unknown>))
      .filter((e): e is ShowcaseExecution => e !== null);

    const orders = (ordersRes.data ?? [])
      .map((r) => mapOrderRow(r as Record<string, unknown>))
      .filter((o): o is ShowcaseOrder => o !== null);

    const snapshots = (snapshotsRes.data ?? [])
      .map((r) => mapSnapshotRow(r as Record<string, unknown>))
      .filter((s): s is ShowcaseSnapshot => s !== null);

    // If any venue has no snapshot in the last 24h (e.g. between scheduled sessions),
    // fetch its most recent balance snapshot so account cards do not render blank.
    const venuesWithRecentSnap = new Set(snapshots.map((s) => s.venue));
    const missingVenues = VENUES.map((v) => v.id).filter(
      (id) => !venuesWithRecentSnap.has(id),
    );
    if (missingVenues.length > 0) {
      const fallbackSnaps = await Promise.all(
        missingVenues.map((venueId) =>
          supabase
            .from("portfolio_snapshots")
            .select(SNAPSHOT_COLUMNS)
            .eq("venue", venueId)
            .order("ts", { ascending: false })
            .limit(1),
        ),
      );
      for (const res of fallbackSnaps) {
        const mapped = (res.data ?? [])
          .map((r) => mapSnapshotRow(r as Record<string, unknown>))
          .filter((s): s is ShowcaseSnapshot => s !== null);
        snapshots.push(...mapped);
      }
      snapshots.sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
    }

    const heartbeats = (heartbeatsRes.data ?? [])
      .map((r) => mapHeartbeatRow(r as Record<string, unknown>))
      .filter((h): h is ShowcaseHeartbeat => h !== null);

    return {
      configured: true,
      candles,
      executions,
      orders,
      snapshots,
      heartbeats,
      loadedAt: new Date().toISOString(),
    };
  } catch {
    return {
      ...emptyInitialState(),
      configured: true,
    };
  }
}

export async function loadVenueDeepDiveState(
  venue: VenueId,
): Promise<VenueDeepDiveState> {
  const supabase = createPublicServerClient();
  const symbols = getVenueSymbols(venue);
  const emptyCandlesBySymbol: Record<string, ShowcaseCandle[]> = Object.fromEntries(
    symbols.map((sym) => [sym, []]),
  );

  if (!supabase) {
    return {
      configured: false,
      venue,
      candlesBySymbol: emptyCandlesBySymbol,
      executions: [],
      orders: [],
      snapshots: [],
      heartbeats: [],
      loadedAt: new Date().toISOString(),
    };
  }

  const since24h = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();

  try {
    const candleQueries = symbols.map((sym) => {
      const filter = buildVenueCandleFilter(venue, sym);
      return supabase
        .from("market_candles")
        .select(CANDLE_COLUMNS)
        .eq("source", filter.source)
        .eq("symbol", filter.symbol)
        .eq("timeframe", filter.timeframe)
        .gte("ts", since24h)
        .order("ts", { ascending: true })
        .limit(1440);
    });

    const [candleResults, execsRes, ordersRes, snapshotsRes, heartbeatsRes] =
      await Promise.all([
        Promise.all(candleQueries),
        supabase
          .from("executions")
          .select(EXECUTION_COLUMNS)
          .eq("venue", venue)
          .order("ts", { ascending: false })
          .limit(150),
        supabase
          .from("orders")
          .select(ORDER_COLUMNS)
          .eq("venue", venue)
          .order("created_at", { ascending: false })
          .limit(200),
        supabase
          .from("portfolio_snapshots")
          .select(SNAPSHOT_COLUMNS)
          .eq("venue", venue)
          .gte("ts", since24h)
          .order("ts", { ascending: true })
          .limit(600),
        supabase
          .from("showcase_heartbeats")
          .select(HEARTBEAT_COLUMNS)
          .eq("venue", venue),
      ]);

    const candlesBySymbol: Record<string, ShowcaseCandle[]> = {};
    symbols.forEach((sym, idx) => {
      const rows = candleResults[idx]?.data ?? [];
      candlesBySymbol[sym] = rows
        .map((r) => mapCandleRow(r as Record<string, unknown>))
        .filter((c): c is ShowcaseCandle => c !== null);
    });

    const executions = (execsRes.data ?? [])
      .map((r) => mapExecutionRow(r as Record<string, unknown>))
      .filter((e): e is ShowcaseExecution => e !== null);

    const orders = (ordersRes.data ?? [])
      .map((r) => mapOrderRow(r as Record<string, unknown>))
      .filter((o): o is ShowcaseOrder => o !== null);

    const snapshots = (snapshotsRes.data ?? [])
      .map((r) => mapSnapshotRow(r as Record<string, unknown>))
      .filter((s): s is ShowcaseSnapshot => s !== null);

    if (snapshots.length === 0) {
      const latestSnapRes = await supabase
        .from("portfolio_snapshots")
        .select(SNAPSHOT_COLUMNS)
        .eq("venue", venue)
        .order("ts", { ascending: false })
        .limit(1);
      const fallback = (latestSnapRes.data ?? [])
        .map((r) => mapSnapshotRow(r as Record<string, unknown>))
        .filter((s): s is ShowcaseSnapshot => s !== null);
      snapshots.push(...fallback);
    }

    const heartbeats = (heartbeatsRes.data ?? [])
      .map((r) => mapHeartbeatRow(r as Record<string, unknown>))
      .filter((h): h is ShowcaseHeartbeat => h !== null);

    return {
      configured: true,
      venue,
      candlesBySymbol,
      executions,
      orders,
      snapshots,
      heartbeats,
      loadedAt: new Date().toISOString(),
    };
  } catch {
    return {
      configured: true,
      venue,
      candlesBySymbol: emptyCandlesBySymbol,
      executions: [],
      orders: [],
      snapshots: [],
      heartbeats: [],
      loadedAt: new Date().toISOString(),
    };
  }
}

export async function fetchCatchUpSince(
  supabase: SupabaseClient,
  sinceIso: string,
): Promise<{
  candles: ShowcaseCandle[];
  executions: ShowcaseExecution[];
  orders: ShowcaseOrder[];
  snapshots: ShowcaseSnapshot[];
  heartbeats: ShowcaseHeartbeat[];
}> {
  const [candlesRes, execsRes, ordersRes, snapshotsRes, heartbeatsRes] =
    await Promise.all([
      supabase
        .from("market_candles")
        .select(CANDLE_COLUMNS)
        .eq("timeframe", "1Min")
        .gte("ts", sinceIso)
        .order("ts", { ascending: true })
        .limit(500),
      supabase
        .from("executions")
        .select(EXECUTION_COLUMNS)
        .gte("ts", sinceIso)
        .order("ts", { ascending: false })
        .limit(50),
      supabase
        .from("orders")
        .select(ORDER_COLUMNS)
        .gte("updated_at", sinceIso)
        .order("updated_at", { ascending: false })
        .limit(100),
      supabase
        .from("portfolio_snapshots")
        .select(SNAPSHOT_COLUMNS)
        .gte("ts", sinceIso)
        .order("ts", { ascending: true })
        .limit(200),
      supabase.from("showcase_heartbeats").select(HEARTBEAT_COLUMNS),
    ]);

  return {
    candles: (candlesRes.data ?? [])
      .map((r) => mapCandleRow(r as Record<string, unknown>))
      .filter((c): c is ShowcaseCandle => c !== null),
    executions: (execsRes.data ?? [])
      .map((r) => mapExecutionRow(r as Record<string, unknown>))
      .filter((e): e is ShowcaseExecution => e !== null),
    orders: (ordersRes.data ?? [])
      .map((r) => mapOrderRow(r as Record<string, unknown>))
      .filter((o): o is ShowcaseOrder => o !== null),
    snapshots: (snapshotsRes.data ?? [])
      .map((r) => mapSnapshotRow(r as Record<string, unknown>))
      .filter((s): s is ShowcaseSnapshot => s !== null),
    heartbeats: (heartbeatsRes.data ?? [])
      .map((r) => mapHeartbeatRow(r as Record<string, unknown>))
      .filter((h): h is ShowcaseHeartbeat => h !== null),
  };
}

export async function fetchOrderMetaById(
  supabase: SupabaseClient,
  orderId: string,
): Promise<{ symbol: string; side: OrderSide; status: string } | null> {
  const { data } = await supabase
    .from("orders")
    .select("symbol, side, status")
    .eq("order_id", orderId)
    .maybeSingle();

  if (!data) return null;
  const sideRaw = String(data.side ?? "BUY").toUpperCase();
  return {
    symbol: String(data.symbol ?? ""),
    side: (sideRaw === "SELL" ? "SELL" : "BUY") as OrderSide,
    status: String(data.status ?? "FILLED"),
  };
}
