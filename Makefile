# Root Makefile — Standardized Local Development Workflow for BaturTrade
.DEFAULT_GOAL := help

COMPOSE := docker compose -f deploy/docker-compose.yml
VENV_BIN := .venv/bin
VENUE ?= all
SIGNED ?=
REQUIRE_KEYS ?=
SERVICE ?=

BACKEND_SERVICES := postgres redis migrate executor-alpaca executor-binance executor-bybit executor-okx telegram sentiment showcase-sync
PIPELINE_SERVICES := ingest engine

.PHONY: help backend pipeline frontend up down restart status logs \
	env-split conncheck check test lint typecheck migrate migrate-local migrate-sql \
	compose-up compose-down run-ingest run-engine run-executor run-telegram run-sentiment

help:
	@printf "\n\033[1mBaturTrade — Standardized Local Commands\033[0m\n\n"
	@printf "  \033[36mCore 3-Command Local Workflow:\033[0m\n"
	@printf "    make backend         Sync .env + start DB, Redis, migrations, 4 executors, Telegram, sentiment\n"
	@printf "    make pipeline        Sync .env + run signed conncheck + start ingest & engine trading pipeline\n"
	@printf "    make frontend        Sync apps/web/.env.local + start Next.js showcase (http://localhost:3000)\n\n"
	@printf "  \033[36mStack Control:\033[0m\n"
	@printf "    make up              Sync .env + start ALL 11 Docker services in one command\n"
	@printf "    make down            Stop all Docker Compose services\n"
	@printf "    make restart         Rebuild & restart all Docker Compose services\n"
	@printf "    make status          Show status of all containers\n"
	@printf "    make logs            Tail logs (optional: make logs SERVICE=ingest)\n\n"
	@printf "  \033[36mVerification & Database:\033[0m\n"
	@printf "    make check           Run full pytest, ruff, mypy, and apps/web typecheck + tests\n"
	@printf "    make conncheck       Read-only venue connectivity check (VENUE=all SIGNED=1)\n"
	@printf "    make migrate         Run Alembic against DIRECT_URL/DATABASE_URL in .env (e.g. Supabase)\n"
	@printf "    make migrate-local   Run Alembic from host against local Compose Postgres (127.0.0.1:5432)\n"
	@printf "    make env-split       Regenerate deploy/.env.* and apps/web/.env.local from root .env\n\n"

env-split:
	$(VENV_BIN)/python scripts/split_env.py

# ------------------------------------------------------------------------------
# Core 3-Command Local Workflow (backend / pipeline / frontend)
# ------------------------------------------------------------------------------

backend: env-split
	$(COMPOSE) up --build -d $(BACKEND_SERVICES)
	@$(COMPOSE) ps -a --format "table {{.Service}}\t{{.State}}\t{{.Status}}"

pipeline: env-split
	$(VENV_BIN)/conncheck --signed
	$(COMPOSE) up --build -d $(PIPELINE_SERVICES)
	@$(COMPOSE) ps -a --format "table {{.Service}}\t{{.State}}\t{{.Status}}"

frontend: env-split
	pnpm --dir apps/web dev

# ------------------------------------------------------------------------------
# Full-Stack & Operations Shortcuts
# ------------------------------------------------------------------------------

up: env-split
	$(COMPOSE) up --build -d
	@$(COMPOSE) ps -a --format "table {{.Service}}\t{{.State}}\t{{.Status}}"

down:
	$(COMPOSE) down

restart: env-split
	$(COMPOSE) down
	$(COMPOSE) up --build -d
	@$(COMPOSE) ps -a --format "table {{.Service}}\t{{.State}}\t{{.Status}}"

status:
	$(COMPOSE) ps -a --format "table {{.Service}}\t{{.State}}\t{{.Status}}"

logs:
	$(COMPOSE) logs -f --tail 100 $(SERVICE)

# Backward-compatible aliases
compose-up: up
compose-down: down

# ------------------------------------------------------------------------------
# Quality, Connectivity & Migrations
# ------------------------------------------------------------------------------

conncheck:
	$(VENV_BIN)/conncheck --venue $(VENUE) \
		$(if $(filter 1 yes true,$(SIGNED)),--signed,) \
		$(if $(filter 1 yes true,$(REQUIRE_KEYS)),--require-keys,)

lint:
	$(VENV_BIN)/ruff check packages services migrations tests scripts

typecheck:
	$(VENV_BIN)/mypy packages services

test:
	$(VENV_BIN)/pytest -q

check: test lint typecheck
	pnpm --dir apps/web run typecheck
	npm --prefix apps/web run test

migrate:
	$(VENV_BIN)/alembic upgrade head

migrate-local:
	DIRECT_URL=postgresql://batur:batur@127.0.0.1:5432/baturtrade $(VENV_BIN)/alembic upgrade head

migrate-sql:
	$(VENV_BIN)/alembic upgrade head --sql

# ------------------------------------------------------------------------------
# Individual Local Host Runners (optional, outside Docker)
# ------------------------------------------------------------------------------

run-ingest:
	$(VENV_BIN)/fastapi dev services/ingest/src/ingest/main.py --port 8080

run-engine:
	$(VENV_BIN)/fastapi dev services/engine/src/engine/main.py --port 8086

run-executor:
	$(VENV_BIN)/fastapi dev services/executor/src/executor/main.py --port 8081

run-telegram:
	$(VENV_BIN)/fastapi dev services/telegram/src/telegram_gw/main.py --port 8085

run-sentiment:
	$(VENV_BIN)/fastapi dev services/sentiment/src/sentiment/main.py --port 8087
