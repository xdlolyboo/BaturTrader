export type VenueId =
  | "alpaca_paper"
  | "binance_testnet"
  | "bybit_testnet"
  | "okx_demo";

export type CandleSource = "ALPACA" | "BINANCE" | "BYBIT" | "OKX";
export type QuoteCurrency = "USD" | "USDT";
export type OrderSide = "BUY" | "SELL";

export type HeartbeatStatus =
  | "online"
  | "degraded"
  | "paused"
  | "killed"
  | "standby";

export interface ShowcaseCandle {
  ts: string; // ISO-8601 UTC timestamp
  timeSec: number; // Unix epoch seconds for lightweight-charts
  symbol: string; // Canonical BASE/QUOTE
  source: CandleSource;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface ShowcaseOrder {
  order_id: string;
  client_order_id: string;
  venue: VenueId;
  symbol: string;
  side: OrderSide;
  order_type: "MARKET" | "LIMIT";
  qty: string | null;
  notional: string | null;
  price: string | null;
  time_in_force: string;
  status: string;
  reject_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface ShowcaseExecution {
  exec_id: string;
  order_id: string;
  venue: VenueId;
  symbol: string;
  side: OrderSide;
  price: string; // Exact decimal string from Postgres NUMERIC
  qty: string;
  fee: string;
  status: string;
  ts: string;
}

export interface ShowcaseTapeItem {
  id: string;
  kind: "execution" | "order";
  venue: VenueId;
  symbol: string;
  side: OrderSide;
  price: string;
  qty: string;
  fee: string;
  status: string;
  ts: string;
  rejectReason?: string | null;
}

export interface ShowcaseSnapshot {
  ts: string;
  venue: VenueId;
  source: CandleSource;
  equity: string;
  cash: string;
  buying_power: string;
  unrealized_pnl: string;
}

export interface ShowcaseHeartbeat {
  service_name: string;
  venue: VenueId | null;
  status: HeartbeatStatus;
  ws_connected: boolean;
  last_bar_age_ms: number | null;
  updated_at: string;
}

export interface VenueBenchmarkRow {
  venue: VenueId;
  quoteCurrency: QuoteCurrency;
  totalOrders: number;
  filledOrders: number;
  rejectedOrders: number;
  rejectRatePct: number;
  avgLifecycleMs: number | null;
  totalFees24h: number;
  latestEquity: string | null;
  return24hPct: number | null;
}

export interface InitialShowcaseState {
  configured: boolean;
  candles: ShowcaseCandle[];
  executions: ShowcaseExecution[];
  orders: ShowcaseOrder[];
  snapshots: ShowcaseSnapshot[];
  heartbeats: ShowcaseHeartbeat[];
  loadedAt: string;
}

export interface VenueDeepDiveState {
  configured: boolean;
  venue: VenueId;
  candlesBySymbol: Record<string, ShowcaseCandle[]>;
  executions: ShowcaseExecution[];
  orders: ShowcaseOrder[];
  snapshots: ShowcaseSnapshot[];
  heartbeats: ShowcaseHeartbeat[];
  loadedAt: string;
}
