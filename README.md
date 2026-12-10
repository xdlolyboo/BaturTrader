# BaturTrade

Autonomous multi-exchange algorithmic paper-trading platform built with **Python 3.12**, **FastAPI**, **Redis Streams**, **Supabase PostgreSQL (RLS + Realtime)**, and **Next.js 15**.

> **Paper & Testnet Only:** Every broker adapter enforces a fail-closed sandbox URL gate (`common.paper_gate`). Real capital is never traded.

## Architecture

| Component | Stack | Host | Purpose |
|---|---|---|---|
| **Live Public Showcase** (`apps/web`) | Next.js 15, Tailwind v4, Supabase Realtime | **Vercel** | 100% public, read-only dashboard showing live exchange prices, simulated balances, and agent trades |
| **Cloud Backend** (`services/cloud`) | FastAPI, `uv` workspace | **FastAPI Cloud** | Unified cloud runtime orchestrating ingest, decision engine, 4 isolated paper executors, and Telegram webhook |
| **Market Ingest** (`services/ingest`) | Async WebSockets, `asyncpg` | FastAPI Cloud / Docker | 1:1 isolated 1-minute candle feeds from Alpaca, Binance, Bybit, and OKX |
| **Decision Engine** (`services/engine`) | Open-core plugin loader | FastAPI Cloud / Docker | Deterministic pre-trade sizing & strategy evaluation (`symbolic_stub` in public repo; private strategies excluded via `.gitignore`) |
| **Paper Executors** (`services/executor`) | 4 isolated OMS engines | FastAPI Cloud / Docker | Strictly isolated USD (Alpaca) and USDT (Binance, Bybit, OKX) simulated execution |
| **Operator Control Plane** (`services/telegram`) | aiogram 3, Redis Leases | FastAPI Cloud / Docker | Remote Telegram alerts, `/status`, `/pnl`, `/positions`, `/pause`, `/kill` |
| **Database & Security** (`migrations/`) | Supabase PostgreSQL 16+ & Alembic | **Supabase** | Row-Level Security separating 5 public read-only showcase tables from locked private signal tables |

## Local Development

```bash
cp .env.example .env
# Fill in your sandbox API keys & Supabase/Redis settings

make backend    # Start local Docker services (Postgres, Redis, Ingest, Engine, 4 Executors, Telegram)
make pipeline   # Run Supabase sync + live connectivity checks
make frontend   # Start Next.js live showcase at http://localhost:3000
make check      # Run full Python (ruff, mypy, pytest) + Web (tsc, vitest) checks
```

## CI/CD Pipeline

Every push to `main` runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml) and [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml):
1. **Secret & Open-Core Guard** — verifies zero `.env*` secrets or private strategy files are tracked, and zero private tables/secrets appear in `apps/web`.
2. **Quality Gate** — runs `ruff`, `mypy`, `pytest`, `tsc --noEmit`, `vitest`, and `next build`.
3. **Database Migrations** — applies `alembic upgrade head` against Supabase `DIRECT_URL` when `migrations/` changes.
4. **Backend Auto-Deploy** — deploys `services/cloud` (`baturtrade-api`) to **FastAPI Cloud** via `fastapi deploy`.
5. **Frontend Auto-Deploy** — **Vercel** automatically builds and deploys `apps/web` on push to `main` (with preview deployments for pull requests).

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for environment variables and GitHub Secrets setup.
