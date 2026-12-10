"""Zero-trust user ID and chat ID allowlist authentication."""

from __future__ import annotations

import structlog
from aiogram.types import Update

from telegram_gw.config import TelegramSettings

log = structlog.get_logger(__name__)


def check_update_authorized(update: Update, settings: TelegramSettings) -> bool:
    """Verify `from_user.id` and `chat.id` against operator allowlists.

    Logs an audit warning and returns False (without replying) if unauthorized.
    """
    user = None
    chat = None
    cmd_kind = "unknown"

    if update.message:
        user = update.message.from_user
        chat = update.message.chat
        cmd_kind = "message"
    elif update.callback_query:
        user = update.callback_query.from_user
        chat = update.callback_query.message.chat if update.callback_query.message else None
        cmd_kind = "callback_query"
    else:
        return False

    user_id = user.id if user else None
    chat_id = chat.id if chat else None
    chat_type = chat.type if chat else None

    if user_id not in settings.allowed_user_ids:
        log.warning(
            "unauthorized_telegram_attempt",
            reason="user_not_allowlisted",
            user_id=user_id,
            chat_id=chat_id,
            update_id=update.update_id,
            kind=cmd_kind,
        )
        return False

    chat_ok = (chat_id == settings.telegram_chat_id) or (
        settings.telegram_allow_private_dm and chat_type == "private"
    )
    if not chat_ok:
        log.warning(
            "unauthorized_telegram_attempt",
            reason="chat_not_allowlisted",
            user_id=user_id,
            chat_id=chat_id,
            update_id=update.update_id,
            kind=cmd_kind,
        )
        return False

    return True
