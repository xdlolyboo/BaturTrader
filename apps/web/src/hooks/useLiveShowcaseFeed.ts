"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getPublicBrowserClient } from "@/lib/supabase/browser";
import {
  fetchCatchUpSince,
  fetchOrderMetaById,
  mapCandleRow,
  mapExecutionRow,
  mapHeartbeatRow,
  mapOrderRow,
  mapSnapshotRow,
} from "@/lib/supabase/queries";
import type {
  InitialShowcaseState,
  ShowcaseCandle,
  ShowcaseExecution,
  ShowcaseHeartbeat,
  ShowcaseOrder,
  ShowcaseSnapshot,
  ShowcaseTapeItem,
} from "@/types/showcase";

export type RealtimeStatus = "connecting" | "live" | "reconnecting" | "standby";

export const LIVE_TAPE_BUFFER_LIMIT = 100;
const MAX_CANDLES_IN_MEMORY = 3200;
const MAX_SNAPSHOTS_IN_MEMORY = 1400;

export function pushToRingBuffer<T>(
  existing: T[],
  incoming: T,
  getKey: (item: T) => string,
  maxItems: number = LIVE_TAPE_BUFFER_LIMIT,
): T[] {
  const key = getKey(incoming);
  const filtered = existing.filter((item) => getKey(item) !== key);
  return [incoming, ...filtered].slice(0, maxItems);
}

interface UseLiveShowcaseFeedOptions {
  initialData: InitialShowcaseState;
  onCandle?: (candle: ShowcaseCandle) => void;
}

export interface LiveShowcaseFeedState {
  status: RealtimeStatus;
  candles: ShowcaseCandle[];
  executions: ShowcaseExecution[];
  orders: ShowcaseOrder[];
  snapshots: ShowcaseSnapshot[];
  heartbeats: ShowcaseHeartbeat[];
  tapeItems: ShowcaseTapeItem[];
  latestCandleTick: ShowcaseCandle | null;
  lastEventAt: string | null;
  newestTapeId: string | null;
}

function buildTapeFromInitial(
  executions: ShowcaseExecution[],
  orders: ShowcaseOrder[],
): ShowcaseTapeItem[] {
  const execItems: ShowcaseTapeItem[] = executions.map((ex) => ({
    id: `exec:${ex.exec_id}`,
    kind: "execution",
    venue: ex.venue,
    symbol: ex.symbol,
    side: ex.side,
    price: ex.price,
    qty: ex.qty,
    fee: ex.fee,
    status: ex.status || "FILLED",
    ts: ex.ts,
  }));

  const nonFillOrderItems: ShowcaseTapeItem[] = orders
    .filter((o) => o.status.toUpperCase() !== "FILLED")
    .map((o) => ({
      id: `order:${o.order_id}:${o.status}`,
      kind: "order",
      venue: o.venue,
      symbol: o.symbol,
      side: o.side,
      price: o.price ?? "—",
      qty: o.qty ?? o.notional ?? "—",
      fee: "0",
      status: o.status,
      ts: o.updated_at || o.created_at,
      rejectReason: o.reject_reason,
    }));

  return [...execItems, ...nonFillOrderItems]
    .sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))
    .slice(0, LIVE_TAPE_BUFFER_LIMIT);
}

export function useLiveShowcaseFeed({
  initialData,
  onCandle,
}: UseLiveShowcaseFeedOptions): LiveShowcaseFeedState {
  const [status, setStatus] = useState<RealtimeStatus>(
    initialData.configured ? "connecting" : "standby",
  );
  const [candles, setCandles] = useState<ShowcaseCandle[]>(initialData.candles);
  const [executions, setExecutions] = useState<ShowcaseExecution[]>(
    initialData.executions.slice(0, LIVE_TAPE_BUFFER_LIMIT),
  );
  const [orders, setOrders] = useState<ShowcaseOrder[]>(initialData.orders);
  const [snapshots, setSnapshots] = useState<ShowcaseSnapshot[]>(
    initialData.snapshots,
  );
  const [heartbeats, setHeartbeats] = useState<ShowcaseHeartbeat[]>(
    initialData.heartbeats,
  );
  const [tapeItems, setTapeItems] = useState<ShowcaseTapeItem[]>(() =>
    buildTapeFromInitial(initialData.executions, initialData.orders),
  );
  const [latestCandleTick, setLatestCandleTick] =
    useState<ShowcaseCandle | null>(null);
  const [lastEventAt, setLastEventAt] = useState<string | null>(
    initialData.loadedAt,
  );
  const [newestTapeId, setNewestTapeId] = useState<string | null>(null);

  const onCandleRef = useRef(onCandle);
  onCandleRef.current = onCandle;

  const lastSeenTsRef = useRef<string>(initialData.loadedAt);
  const wasDisconnectedRef = useRef<boolean>(false);

  const ordersByIdRef = useRef<Map<string, ShowcaseOrder>>(new Map());
  useEffect(() => {
    const next = new Map<string, ShowcaseOrder>();
    for (const o of orders) {
      next.set(o.order_id, o);
    }
    ordersByIdRef.current = next;
  }, [orders]);

  const runCatchUp = useCallback(async () => {
    const supabase = getPublicBrowserClient();
    if (!supabase) return;
    try {
      const since =
        lastSeenTsRef.current ||
        new Date(Date.now() - 5 * 60 * 1000).toISOString();
      const caught = await fetchCatchUpSince(supabase, since);
      const nowIso = new Date().toISOString();
      lastSeenTsRef.current = nowIso;
      setLastEventAt(nowIso);

      if (caught.candles.length > 0) {
        setCandles((prev) => {
          const map = new Map<string, ShowcaseCandle>();
          for (const c of prev) {
            map.set(`${c.source}:${c.symbol}:${c.timeSec}`, c);
          }
          for (const c of caught.candles) {
            map.set(`${c.source}:${c.symbol}:${c.timeSec}`, c);
          }
          return Array.from(map.values())
            .sort((a, b) => a.timeSec - b.timeSec)
            .slice(-MAX_CANDLES_IN_MEMORY);
        });
      }

      if (caught.orders.length > 0) {
        setOrders((prev) => {
          const map = new Map<string, ShowcaseOrder>();
          for (const o of prev) map.set(o.order_id, o);
          for (const o of caught.orders) map.set(o.order_id, o);
          return Array.from(map.values())
            .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
            .slice(0, 200);
        });
      }

      if (caught.executions.length > 0) {
        setExecutions((prev) => {
          let next = prev;
          for (const ex of caught.executions.slice().reverse()) {
            next = pushToRingBuffer(
              next,
              ex,
              (item) => item.exec_id,
              LIVE_TAPE_BUFFER_LIMIT,
            );
          }
          return next;
        });
        setTapeItems((prev) => {
          let next = prev;
          for (const ex of caught.executions.slice().reverse()) {
            next = pushToRingBuffer(
              next,
              {
                id: `exec:${ex.exec_id}`,
                kind: "execution",
                venue: ex.venue,
                symbol: ex.symbol,
                side: ex.side,
                price: ex.price,
                qty: ex.qty,
                fee: ex.fee,
                status: ex.status || "FILLED",
                ts: ex.ts,
              },
              (item) => item.id,
              LIVE_TAPE_BUFFER_LIMIT,
            );
          }
          return next;
        });
      }

      if (caught.snapshots.length > 0) {
        setSnapshots((prev) => {
          const map = new Map<string, ShowcaseSnapshot>();
          for (const s of prev) map.set(`${s.venue}:${s.ts}`, s);
          for (const s of caught.snapshots) map.set(`${s.venue}:${s.ts}`, s);
          return Array.from(map.values())
            .sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts))
            .slice(-MAX_SNAPSHOTS_IN_MEMORY);
        });
      }

      if (caught.heartbeats.length > 0) {
        setHeartbeats((prev) => {
          const map = new Map<string, ShowcaseHeartbeat>();
          for (const h of prev) map.set(h.service_name, h);
          for (const h of caught.heartbeats) map.set(h.service_name, h);
          return Array.from(map.values());
        });
      }
    } catch {
      // Transient catch-up failure is non-fatal; next Realtime tick recovers.
    }
  }, []);

  useEffect(() => {
    const supabase = getPublicBrowserClient();
    if (!supabase) {
      setStatus("standby");
      return;
    }

    const channel = supabase
      .channel("batur-public-showcase")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "market_candles" },
        (payload) => {
          const candle = mapCandleRow(
            (payload.new ?? {}) as Record<string, unknown>,
          );
          if (!candle) return;
          lastSeenTsRef.current = candle.ts;
          setLastEventAt(new Date().toISOString());
          setLatestCandleTick(candle);
          onCandleRef.current?.(candle);
          setCandles((prev) => {
            const key = `${candle.source}:${candle.symbol}:${candle.timeSec}`;
            const idx = prev.findIndex(
              (c) => `${c.source}:${c.symbol}:${c.timeSec}` === key,
            );
            if (idx >= 0) {
              const copy = prev.slice();
              copy[idx] = candle;
              return copy;
            }
            return [...prev, candle].slice(-MAX_CANDLES_IN_MEMORY);
          });
        },
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "orders" },
        (payload) => {
          const order = mapOrderRow(
            (payload.new ?? {}) as Record<string, unknown>,
          );
          if (!order) return;
          lastSeenTsRef.current = order.updated_at || order.created_at;
          setLastEventAt(new Date().toISOString());
          ordersByIdRef.current.set(order.order_id, order);

          setOrders((prev) =>
            pushToRingBuffer(prev, order, (o) => o.order_id, 200),
          );

          if (order.status.toUpperCase() !== "FILLED") {
            const tapeId = `order:${order.order_id}:${order.status}`;
            setNewestTapeId(tapeId);
            setTapeItems((prev) =>
              pushToRingBuffer(
                prev,
                {
                  id: tapeId,
                  kind: "order",
                  venue: order.venue,
                  symbol: order.symbol,
                  side: order.side,
                  price: order.price ?? "—",
                  qty: order.qty ?? order.notional ?? "—",
                  fee: "0",
                  status: order.status,
                  ts: order.updated_at || order.created_at,
                  rejectReason: order.reject_reason,
                },
                (item) => item.id,
                LIVE_TAPE_BUFFER_LIMIT,
              ),
            );
          }
        },
      )
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "executions" },
        (payload) => {
          const raw = (payload.new ?? {}) as Record<string, unknown>;
          const mapped = mapExecutionRow(raw);
          if (!mapped) return;

          const enrichAndCommit = async () => {
            let enriched = mapped;
            if (!enriched.symbol) {
              const cachedOrder = ordersByIdRef.current.get(enriched.order_id);
              if (cachedOrder) {
                enriched = {
                  ...enriched,
                  symbol: cachedOrder.symbol,
                  side: cachedOrder.side,
                  status: cachedOrder.status || "FILLED",
                };
              } else {
                const fetched = await fetchOrderMetaById(
                  supabase,
                  enriched.order_id,
                );
                if (fetched) {
                  enriched = {
                    ...enriched,
                    symbol: fetched.symbol,
                    side: fetched.side,
                    status: fetched.status || "FILLED",
                  };
                }
              }
            }

            lastSeenTsRef.current = enriched.ts;
            setLastEventAt(new Date().toISOString());
            const tapeId = `exec:${enriched.exec_id}`;
            setNewestTapeId(tapeId);

            setExecutions((prev) =>
              pushToRingBuffer(
                prev,
                enriched,
                (item) => item.exec_id,
                LIVE_TAPE_BUFFER_LIMIT,
              ),
            );
            setTapeItems((prev) =>
              pushToRingBuffer(
                prev,
                {
                  id: tapeId,
                  kind: "execution",
                  venue: enriched.venue,
                  symbol: enriched.symbol,
                  side: enriched.side,
                  price: enriched.price,
                  qty: enriched.qty,
                  fee: enriched.fee,
                  status: enriched.status || "FILLED",
                  ts: enriched.ts,
                },
                (item) => item.id,
                LIVE_TAPE_BUFFER_LIMIT,
              ),
            );
          };

          void enrichAndCommit();
        },
      )
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "portfolio_snapshots" },
        (payload) => {
          const snap = mapSnapshotRow(
            (payload.new ?? {}) as Record<string, unknown>,
          );
          if (!snap) return;
          lastSeenTsRef.current = snap.ts;
          setLastEventAt(new Date().toISOString());
          setSnapshots((prev) => {
            const exists = prev.some(
              (s) => s.venue === snap.venue && s.ts === snap.ts,
            );
            if (exists) return prev;
            return [...prev, snap].slice(-MAX_SNAPSHOTS_IN_MEMORY);
          });
        },
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "showcase_heartbeats" },
        (payload) => {
          const hb = mapHeartbeatRow(
            (payload.new ?? {}) as Record<string, unknown>,
          );
          if (!hb) return;
          setLastEventAt(new Date().toISOString());
          setHeartbeats((prev) => {
            const idx = prev.findIndex(
              (item) => item.service_name === hb.service_name,
            );
            if (idx >= 0) {
              const copy = prev.slice();
              copy[idx] = hb;
              return copy;
            }
            return [...prev, hb];
          });
        },
      )
      .subscribe((state) => {
        if (state === "SUBSCRIBED") {
          setStatus("live");
          if (wasDisconnectedRef.current) {
            wasDisconnectedRef.current = false;
            void runCatchUp();
          }
        } else if (
          state === "CLOSED" ||
          state === "CHANNEL_ERROR" ||
          state === "TIMED_OUT"
        ) {
          wasDisconnectedRef.current = true;
          setStatus("reconnecting");
        }
      });

    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void runCatchUp();
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);

    // Gentle periodic sync so all 4 exchange charts stay fresh even if a realtime frame is missed
    const syncTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void runCatchUp();
      }
    }, 15_000);

    return () => {
      window.clearInterval(syncTimer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      void supabase.removeChannel(channel);
    };
  }, [runCatchUp]);

  return useMemo(
    () => ({
      status,
      candles,
      executions,
      orders,
      snapshots,
      heartbeats,
      tapeItems,
      latestCandleTick,
      lastEventAt,
      newestTapeId,
    }),
    [
      status,
      candles,
      executions,
      orders,
      snapshots,
      heartbeats,
      tapeItems,
      latestCandleTick,
      lastEventAt,
      newestTapeId,
    ],
  );
}
