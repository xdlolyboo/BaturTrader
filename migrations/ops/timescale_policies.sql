-- Optional ops script for self-hosted TimescaleDB (TSL license required; do not run on Supabase)
ALTER TABLE market_candles SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'symbol, source, timeframe',
    timescaledb.compress_orderby = 'ts DESC'
);
SELECT add_compression_policy('market_candles', INTERVAL '14 days', if_not_exists => TRUE);
