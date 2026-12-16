"""FastAPI webhook endpoint with constant-time secret verification and Redis dedup."""

from __future__ import annotations

import secrets
from typing import Any

import structlog
from aiogram.types import Update
from fastapi import APIRouter, Header, HTTPException, Request, status

from telegram_gw.auth import check_update_authorized
from telegram_gw.dedup import claim_update_id

log = structlog.get_logger(__name__)


def create_webhook_router() -> APIRouter:
    """Create the `POST /telegram/webhook` FastAPI router."""
    router = APIRouter()

    @router.post("/telegram/webhook", status_code=status.HTTP_200_OK)
    async def telegram_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        ctx = getattr(request.app.state, "ctx", None)
        if ctx is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="telegram runtime not active",
            )
        expected_secret = ctx.settings.telegram_webhook_secret.get_secret_value()

        # Step 1: Constant-time secret token verification BEFORE JSON parsing or Redis
        if (
            not expected_secret
            or not x_telegram_bot_api_secret_token
            or not secrets.compare_digest(x_telegram_bot_api_secret_token, expected_secret)
        ):
            log.warning(
                "webhook_invalid_secret_token",
                client_host=request.client.host if request.client else "unknown",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid secret token",
            )

        raw_body = await request.json()
        update = Update.model_validate(raw_body)

        # Step 2: Deduplicate Telegram update_id in Redis (NX EX 86400)
        if not await claim_update_id(ctx.redis, update.update_id):
            return {"ok": True, "deduped": True}

        # Step 3: User ID + Chat ID allowlist (silent drop -> 200 OK)
        if not check_update_authorized(update, ctx.settings):
            return {"ok": True}

        # Step 4: ACK fast (200 OK) and dispatch update in a supervised background task
        ctx.spawn(ctx.dp.feed_update(ctx.bot, update, ctx=ctx))
        return {"ok": True}

    return router
