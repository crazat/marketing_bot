"""
Inbound Telegram webhook verification.

The Telegram webhook paths are exempt from the API-key middleware (Telegram
cannot send our API key), so without a check anyone who can reach the server
could approve or reject pending items. This module closes that gap in two ways:

1. Secret token: Telegram sends the ``secret_token`` given to ``setWebhook`` in
   the ``X-Telegram-Bot-Api-Secret-Token`` header. We require it to match
   ``TELEGRAM_WEBHOOK_SECRET`` (env or config/secrets.json).
2. Sender: the callback must come from the configured ``TELEGRAM_CHAT_ID``.

Fail closed: if no secret is configured, webhook updates are rejected. For a
short migration window, ``TELEGRAM_WEBHOOK_ALLOW_UNSIGNED=true`` skips the
secret check (the sender check still applies).

Register the webhook with the secret once:
    POST https://api.telegram.org/bot{TOKEN}/setWebhook
      url=https://your-host/api/telegram/webhook
      secret_token=<same value as TELEGRAM_WEBHOOK_SECRET>
"""

from __future__ import annotations

import logging
import os
import secrets as _secrets
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


def _truthy(value: Optional[str]) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _config_value(name: str) -> str:
    value = os.getenv(name)
    if value:
        return value.strip()
    try:
        from utils import config  # project-level secrets loader

        return str(config.load_secrets().get(name, "") or "").strip()
    except Exception as exc:  # secrets file missing or unreadable
        logger.debug("webhook_guard: could not read %s from secrets: %s", name, exc)
        return ""


def _sender_ids(update: Dict[str, Any]) -> set[str]:
    cq = update.get("callback_query") or {}
    ids = set()
    from_id = (cq.get("from") or {}).get("id")
    if from_id is not None:
        ids.add(str(from_id))
    chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id")
    if chat_id is not None:
        ids.add(str(chat_id))
    return ids


def verify_telegram_request(request: Request, update: Dict[str, Any]) -> None:
    """Raise 401/403 unless the request is a genuine update from our chat."""
    expected_secret = _config_value("TELEGRAM_WEBHOOK_SECRET")
    if expected_secret:
        provided = request.headers.get(SECRET_HEADER, "")
        if not _secrets.compare_digest(provided, expected_secret):
            logger.warning("Telegram webhook rejected: bad or missing secret token")
            raise HTTPException(status_code=401, detail="invalid_webhook_secret")
    elif not _truthy(os.getenv("TELEGRAM_WEBHOOK_ALLOW_UNSIGNED")):
        logger.error(
            "Telegram webhook rejected: TELEGRAM_WEBHOOK_SECRET is not set. "
            "Set it and re-run setWebhook with secret_token."
        )
        raise HTTPException(status_code=503, detail="webhook_secret_not_configured")

    if not update.get("callback_query"):
        return  # non-callback updates are ignored by the handlers

    expected_chat = _config_value("TELEGRAM_CHAT_ID")
    if not expected_chat:
        logger.error("Telegram webhook rejected: TELEGRAM_CHAT_ID is not set")
        raise HTTPException(status_code=503, detail="telegram_chat_not_configured")
    if expected_chat not in _sender_ids(update):
        logger.warning("Telegram webhook rejected: callback from an unknown chat")
        raise HTTPException(status_code=403, detail="unknown_sender")
