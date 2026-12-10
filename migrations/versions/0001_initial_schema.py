"""Initial multi-venue paper schema (plain Postgres 16+ compatible; TimescaleDB optional).

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-10-21 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Each entry is executed as a single statement so asyncpg never raises
# "cannot insert multiple commands into a prepared statement".
UPGRADE_STATEMENTS: tuple[str, ...] = (
    "CREATE EXTENSION IF NOT EXISTS pgcrypto",
    # 1. market_candles (optional hypertable)
    """
    CREATE TABLE market_candles (
        candle_id       UUID            NOT NULL DEFAULT gen_random_uuid(),
        ts              TIMESTAMPTZ     NOT NULL,
        symbol          TEXT            NOT NULL,
        timeframe       TEXT            NOT NULL CHECK (timeframe = '1Min'),
        open            NUMERIC(38, 18) NOT NULL,
        high            NUMERIC(38, 18) NOT NULL,
        low             NUMERIC(38, 18) NOT NULL,
        close           NUMERIC(38, 18) NOT NULL,
        volume          NUMERIC(38, 18) NOT NULL,
        vwap            NUMERIC(38, 18),
        exchange        TEXT,
        source          TEXT            NOT NULL
                        CHECK (source IN ('ALPACA', 'BINANCE', 'BYBIT', 'OKX')),
        event_id        UUID,
        ingested_at     TIMESTAMPTZ     NOT NULL DEFAULT now(),
        PRIMARY KEY (symbol, timeframe, ts, source)
    )
    """,
    "CREATE INDEX idx_market_candles_symbol_ts ON market_candles (symbol, ts DESC)",
    "CREATE INDEX idx_market_candles_source_symbol_ts ON market_candles (source, symbol, ts DESC)",
    "CREATE INDEX idx_market_candles_event_id ON market_candles (event_id) WHERE event_id IS NOT NULL",
    # 2. orders
    """
    CREATE TABLE orders (
        order_id          UUID            PRIMARY KEY DEFAULT gen_random_uuid(),
        client_order_id   TEXT            NOT NULL,
        broker_order_id   TEXT,
        signal_id         UUID,
        venue             TEXT            NOT NULL
                          CHECK (venue IN (
                              'alpaca_paper',
                              'binance_testnet',
                              'bybit_testnet',
                              'okx_demo'
                          )),
        symbol            TEXT            NOT NULL,
        side              TEXT            NOT NULL CHECK (side IN ('BUY', 'SELL')),
        order_type        TEXT            NOT NULL CHECK (order_type IN ('MARKET', 'LIMIT')),
        qty               NUMERIC(38, 18),
        notional          NUMERIC(38, 18),
        price             NUMERIC(38, 18),
        time_in_force     TEXT            NOT NULL,
        status            TEXT            NOT NULL,
        reject_reason     TEXT,
        created_at        TIMESTAMPTZ     NOT NULL DEFAULT now(),
        updated_at        TIMESTAMPTZ     NOT NULL DEFAULT now(),
        CONSTRAINT orders_qty_or_notional CHECK (qty IS NOT NULL OR notional IS NOT NULL),
        CONSTRAINT uq_orders_order_id_venue UNIQUE (order_id, venue)
    )
    """,
    "CREATE UNIQUE INDEX uq_orders_client_order_id ON orders (client_order_id)",
    "CREATE INDEX idx_orders_broker_order_id ON orders (broker_order_id) WHERE broker_order_id IS NOT NULL",
    "CREATE INDEX idx_orders_venue_symbol_created ON orders (venue, symbol, created_at DESC)",
    "CREATE INDEX idx_orders_venue_status ON orders (venue, status)",
    # 3. executions (fills / trades)
    """
    CREATE TABLE executions (
        exec_id        UUID            PRIMARY KEY DEFAULT gen_random_uuid(),
        order_id       UUID            NOT NULL,
        venue          TEXT            NOT NULL
                       CHECK (venue IN (
                           'alpaca_paper',
                           'binance_testnet',
                           'bybit_testnet',
                           'okx_demo'
                       )),
        broker_exec_id TEXT,
        price          NUMERIC(38, 18) NOT NULL,
        qty            NUMERIC(38, 18) NOT NULL,
        fee            NUMERIC(38, 18),
        ts             TIMESTAMPTZ     NOT NULL,
        created_at     TIMESTAMPTZ     NOT NULL DEFAULT now(),
        CONSTRAINT fk_executions_order_venue
            FOREIGN KEY (order_id, venue) REFERENCES orders (order_id, venue)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_executions_venue_broker_exec_id
        ON executions (venue, broker_exec_id)
        WHERE broker_exec_id IS NOT NULL
    """,
    "CREATE INDEX idx_executions_order_id ON executions (order_id)",
    "CREATE INDEX idx_executions_venue_ts ON executions (venue, ts DESC)",
    # 4. strategy_signals
    """
    CREATE TABLE strategy_signals (
        signal_id      UUID             PRIMARY KEY DEFAULT gen_random_uuid(),
        strategy_name  TEXT             NOT NULL,
        venue          TEXT             NOT NULL
                       CHECK (venue IN (
                           'alpaca_paper',
                           'binance_testnet',
                           'bybit_testnet',
                           'okx_demo'
                       )),
        symbol         TEXT             NOT NULL,
        direction      TEXT             NOT NULL,
        confidence     DOUBLE PRECISION NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
        metadata       JSONB,
        bar_event_id   UUID,
        ts             TIMESTAMPTZ      NOT NULL,
        created_at     TIMESTAMPTZ      NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_strategy_signals_venue_symbol_ts ON strategy_signals (venue, symbol, ts DESC)",
    "CREATE INDEX idx_strategy_signals_strategy_ts ON strategy_signals (strategy_name, ts DESC)",
    # 5. portfolio_snapshots (optional hypertable)
    """
    CREATE TABLE portfolio_snapshots (
        ts              TIMESTAMPTZ     NOT NULL,
        venue           TEXT            NOT NULL
                        CHECK (venue IN (
                            'alpaca_paper',
                            'binance_testnet',
                            'bybit_testnet',
                            'okx_demo'
                        )),
        source          TEXT            NOT NULL,
        equity          NUMERIC(38, 18) NOT NULL,
        cash            NUMERIC(38, 18) NOT NULL,
        buying_power    NUMERIC(38, 18) NOT NULL,
        unrealized_pnl  NUMERIC(38, 18) NOT NULL,
        PRIMARY KEY (ts, venue),
        CONSTRAINT snapshots_venue_source CHECK (
            (venue = 'alpaca_paper' AND source = 'ALPACA')
            OR (venue = 'binance_testnet' AND source = 'BINANCE')
            OR (venue = 'bybit_testnet' AND source = 'BYBIT')
            OR (venue = 'okx_demo' AND source = 'OKX')
        )
    )
    """,
    "CREATE INDEX idx_portfolio_snapshots_venue_ts ON portfolio_snapshots (venue, ts DESC)",
    # 6. sentiment_scores (optional hypertable)
    """
    CREATE TABLE sentiment_scores (
        event_id           UUID             NOT NULL DEFAULT gen_random_uuid(),
        source_id          TEXT             NOT NULL,
        symbol             TEXT             NOT NULL,
        raw_score          DOUBLE PRECISION NOT NULL,
        legit_flag         BOOLEAN          NOT NULL DEFAULT FALSE,
        legitimacy_score   DOUBLE PRECISION,
        urgency_weight     DOUBLE PRECISION,
        llm_verified       BOOLEAN,
        suggested_action   TEXT,
        headline           TEXT,
        ts                 TIMESTAMPTZ      NOT NULL,
        created_at         TIMESTAMPTZ      NOT NULL DEFAULT now(),
        PRIMARY KEY (source_id, symbol, ts)
    )
    """,
    "CREATE INDEX idx_sentiment_scores_symbol_ts ON sentiment_scores (symbol, ts DESC)",
    """
    CREATE INDEX idx_sentiment_scores_legit
        ON sentiment_scores (symbol, ts DESC)
        WHERE legit_flag = TRUE
    """,
    # 7. showcase_heartbeats
    """
    CREATE TABLE showcase_heartbeats (
        service_name     TEXT            PRIMARY KEY,
        venue            TEXT
                         CHECK (venue IS NULL OR venue IN (
                             'alpaca_paper',
                             'binance_testnet',
                             'bybit_testnet',
                             'okx_demo'
                         )),
        status           TEXT            NOT NULL
                         CHECK (status IN ('online', 'degraded', 'paused', 'killed', 'standby')),
        ws_connected     BOOLEAN         NOT NULL DEFAULT FALSE,
        last_bar_age_ms  BIGINT,
        updated_at       TIMESTAMPTZ     NOT NULL DEFAULT now()
    )
    """,
    # 8. Mandatory Row-Level Security (RLS) & Supabase Realtime Publication
    "ALTER TABLE market_candles ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE orders ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE executions ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE strategy_signals ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE portfolio_snapshots ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE sentiment_scores ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE showcase_heartbeats ENABLE ROW LEVEL SECURITY",
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON market_candles, orders, executions, strategy_signals,
                          portfolio_snapshots, sentiment_scores, showcase_heartbeats FROM anon;
            GRANT SELECT ON market_candles, orders, executions,
                            portfolio_snapshots, showcase_heartbeats TO anon;

            CREATE POLICY public_read_market_candles
                ON market_candles FOR SELECT TO anon USING (true);
            CREATE POLICY public_read_orders
                ON orders FOR SELECT TO anon USING (true);
            CREATE POLICY public_read_executions
                ON executions FOR SELECT TO anon USING (true);
            CREATE POLICY public_read_portfolio_snapshots
                ON portfolio_snapshots FOR SELECT TO anon USING (true);
            CREATE POLICY public_read_showcase_heartbeats
                ON showcase_heartbeats FOR SELECT TO anon USING (true);
        END IF;

        IF EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime') THEN
            ALTER PUBLICATION supabase_realtime ADD TABLE
                market_candles,
                orders,
                executions,
                portfolio_snapshots,
                showcase_heartbeats;
        END IF;
    END
    $$
    """,
    # 9. Optional Local TimescaleDB promotion (no-op on Supabase plain Postgres 16+)
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb') THEN
            BEGIN
                CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;
                PERFORM create_hypertable(
                    'market_candles',
                    'ts',
                    chunk_time_interval => INTERVAL '7 days',
                    if_not_exists => TRUE
                );
                PERFORM create_hypertable(
                    'portfolio_snapshots',
                    'ts',
                    chunk_time_interval => INTERVAL '30 days',
                    if_not_exists => TRUE
                );
                PERFORM create_hypertable(
                    'sentiment_scores',
                    'ts',
                    chunk_time_interval => INTERVAL '7 days',
                    if_not_exists => TRUE
                );
            EXCEPTION WHEN OTHERS THEN
                RAISE NOTICE 'TimescaleDB extension/hypertable skipped: %', SQLERRM;
            END;
        END IF;
    END
    $$
    """,
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS showcase_heartbeats",
    "DROP TABLE IF EXISTS sentiment_scores",
    "DROP TABLE IF EXISTS portfolio_snapshots",
    "DROP TABLE IF EXISTS strategy_signals",
    "DROP TABLE IF EXISTS executions",
    "DROP TABLE IF EXISTS orders",
    "DROP TABLE IF EXISTS market_candles",
)


def upgrade() -> None:
    for stmt in UPGRADE_STATEMENTS:
        op.execute(stmt.strip())


def downgrade() -> None:
    for stmt in DOWNGRADE_STATEMENTS:
        op.execute(stmt.strip())
