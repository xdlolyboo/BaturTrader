"""Structured JSON logging with automatic secret redaction."""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from typing import Any

import structlog

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "api_key",
    "api_secret",
    "passphrase",
    "token",
    "authorization",
    "password",
    "secret",
    "database_url",
    "direct_url",
    "postgres_dsn",
    "redis_url",
)

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)
_URL_CRED_RE = re.compile(r"://([^:/@\s]+):([^@\s]+)@")


def _is_sensitive_key(key: str) -> bool:
    lower = key.lower()
    return any(tok in lower for tok in _SENSITIVE_KEY_TOKENS)


def _redact_string(text: str) -> str:
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", text)
    redacted = _URL_CRED_RE.sub(r"://\1:[REDACTED]@", redacted)
    return redacted


def _redact_value(value: Any, *, key: str = "") -> Any:
    if key and _is_sensitive_key(key):
        return "[REDACTED]" if value else value
    if isinstance(value, dict):
        return {k: _redact_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    return value


def redact_secrets_processor(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Structlog processor that redacts credentials and bearer tokens before JSON rendering."""
    return {k: _redact_value(v, key=str(k)) for k, v in event_dict.items()}


def configure_logging(service_name: str, level: str = "INFO") -> None:
    """Configure structlog JSON logging bound to `service_name` with secret redaction."""
    numeric_level = getattr(logging, level.strip().upper(), logging.INFO)
    logging.basicConfig(
        format="%(message)s",
        level=numeric_level,
        force=True,
    )

    def _bind_service(
        _logger: Any,
        _method_name: str,
        event_dict: MutableMapping[str, Any],
    ) -> MutableMapping[str, Any]:
        event_dict.setdefault("service", service_name)
        return event_dict

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            _bind_service,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            redact_secrets_processor,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )
