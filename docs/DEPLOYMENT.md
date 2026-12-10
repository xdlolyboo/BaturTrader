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

### Repository Variables (optional)
- `BACKEND_HEALTH_URL` — e.g. `https://baturtrade-api.fastapicloud.dev/healthz` (enables post-deploy smoke test in CI)
- `VERCEL_DEPLOY_FROM_CI` — leave unset (default uses Vercel's native Git integration); set `true` + `VERCEL_TOKEN`, `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` only if deploying via CI `--prebuilt`.

## FastAPI Cloud Environment Variables (`baturtrade-api`)

Set via `fastapi cloud env set <KEY> --app-id <APP_ID> --secret --no-redeploy`:
- **Database & Bus:** `DATABASE_URL` (Supabase Supavisor pooler `:6543`), `REDIS_URL` (Redis Cloud)
- **Safety & Admin:** `TRADING_MODE=paper`, `ENVIRONMENT=cloud`, `DOCS_ENABLED=false`, `OPS_CONTROL_TOKEN`
- **Exchange Paper/Testnet Keys:** `ALPACA_API_KEY`, `ALPACA_API_SECRET`, `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `BYBIT_API_KEY`, `BYBIT_API_SECRET`, `OKX_API_KEY`, `OKX_API_SECRET`, `OKX_API_PASSPHRASE`
- **Telegram Webhook:** `TELEGRAM_MODE=webhook`, `PUBLIC_BASE_URL=https://baturtrade-api.fastapicloud.dev`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ALLOWED_USER_IDS`

## Vercel Environment Variables (`baturtrade`, `Root Directory = apps/web`)

Public config ONLY (zero secrets ever on Vercel):
- `NEXT_PUBLIC_SUPABASE_URL=https://jaaqdtjlwyspixeuwbwl.supabase.co`
- `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<Supabase publishable anon key>`
- `NEXT_PUBLIC_GITHUB_REPO_URL=https://github.com/xdlolyboo/BaturTrader`
- `NEXT_PUBLIC_SHOWCASE_TITLE=BaturTrade Live`
