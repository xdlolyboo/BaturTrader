# BaturTrade Cloud Hosting & CI/CD Guide

## Architecture Overview

| Layer | Host | Source / Directory | Auto-Deploy Trigger |
|---|---|---|---|
| **Frontend Showcase** | Vercel (`baturtrade`) | `apps/web` (Next.js 15, public read-only) | Vercel Git integration on push to `main` (PR previews enabled) |
| **Backend Runtime** | FastAPI Cloud (`baturtrade-api`) | `services/cloud` (`cloud_api.main:app`) | GitHub Actions `.github/workflows/deploy.yml` (`fastapi deploy`) |
| **Database & Realtime** | Supabase (`BaturTrader` · `jaaqdtjlwyspixeuwbwl`) | `migrations/` (Alembic + RLS) | GitHub Actions `migrate-supabase` job on `migrations/` changes |
| **Message Bus** | Redis Cloud | Streams, leader leases, kill switches | Shared by `baturtrade-api` |

## Required GitHub Repository Secrets (`Settings → Secrets and variables → Actions`)

### Secrets
- `FASTAPI_CLOUD_APP_ID` — FastAPI Cloud UUID for `baturtrade-api`
- `FASTAPI_CLOUD_TOKEN` — FastAPI Cloud deploy token (`fastapi cloud tokens create`)
- `DIRECT_URL` — Supabase Postgres Direct connection string (`postgresql://postgres:<DB_PASSWORD>@db.jaaqdtjlwyspixeuwbwl.supabase.co:5432/postgres`) for automatic Alembic migrations
- `OPS_CONTROL_TOKEN` — Bearer token used by `.github/workflows/scheduled-wake.yml` to wake `POST /ops/wake` during Hobby scheduled trading windows

### Repository Variables (optional)
- `BACKEND_HEALTH_URL` — e.g. `https://baturtrade-api.fastapicloud.dev/healthz` (enables post-deploy smoke test in CI)
- `BACKEND_BASE_URL` — e.g. `https://baturtrade-api.fastapicloud.dev` (used by `.github/workflows/scheduled-wake.yml`)
- `BATUR_WAKE_ENABLED` — set to `true` on FastAPI Cloud Hobby to wake `baturtrade-api` 4×/day (`06:00, 10:00, 14:00, 18:00 UTC` ≈ 120 replica-hours/month out of 180h Hobby quota); set to `false` when upgrading to Pro (`min_replicas=1` always-on)
- `VERCEL_DEPLOY_FROM_CI` — leave unset (default uses Vercel's native Git integration); set `true` + `VERCEL_TOKEN`, `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` only if deploying via CI `--prebuilt`.

## FastAPI Cloud Environment Variables (`baturtrade-api`)

Set via `fastapi cloud env set <KEY> --app-id <APP_ID> --secret --no-redeploy`:
- **Database & Bus:** `DATABASE_URL` (Supabase Supavisor pooler `:6543`), `REDIS_URL` (Redis Cloud)
- **Safety & Admin:** `TRADING_MODE=paper`, `ENVIRONMENT=cloud`, `DOCS_ENABLED=false`, `OPS_CONTROL_TOKEN`
- **Strategy & Cloud Runtime:**
  - `ENGINE_STRATEGY_MODULE=engine.strategies.private.registry:build_strategy_set` (deploy from local checkout via `fastapi cloud deploy --app-id <APP_ID>` so gitignored `private/` strategies are bundled; public CI defaults to non-trading `symbolic_stub`)
  - `ENGINE_MAX_LIVE_BAR_AGE_MS=180000` (backfilled bars warm up indicators without firing trades on stale historical bars)
  - `EXECUTOR_PRICE_MAX_AGE_MS=90000` (staleness threshold measured from 1Min candle close)
  - `CLOUD_ENABLED_VENUES` — optional CSV (e.g. `alpaca_paper,okx_demo` on `us-east-1` where Binance Testnet REST returns 451 and Bybit Testnet returns 403; leave unset on EU/non-US hosts to run all 4 venues)
- **Exchange Paper/Testnet Keys:** `ALPACA_API_KEY`, `ALPACA_API_SECRET`, `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `BYBIT_API_KEY`, `BYBIT_API_SECRET`, `OKX_API_KEY`, `OKX_API_SECRET`, `OKX_API_PASSPHRASE`
- **Telegram Webhook:** `TELEGRAM_MODE=webhook`, `PUBLIC_BASE_URL=https://baturtrade-api.fastapicloud.dev`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ALLOWED_USER_IDS`

## Vercel Environment Variables (`baturtrade`, `Root Directory = apps/web`)

Public config ONLY (zero secrets ever on Vercel):
- `NEXT_PUBLIC_SUPABASE_URL=https://jaaqdtjlwyspixeuwbwl.supabase.co`
- `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<Supabase publishable anon key>`
- `NEXT_PUBLIC_GITHUB_REPO_URL=https://github.com/xdlolyboo/BaturTrader`
- `NEXT_PUBLIC_SHOWCASE_TITLE=BaturTrade Live`
