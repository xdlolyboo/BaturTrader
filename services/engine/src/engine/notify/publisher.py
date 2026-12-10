"""System notification publisher onto `notifications.outbound`."""

from __future__ import annotations

import time
import uuid
from typing import Any

import redis.asyncio as redis
from common.bus import publish_envelope
from common.contracts import (
    VALID_VENUES,
    NotificationEvent,
    NotificationKind,
    NotificationSeverity,
)

from engine.bus.ids import ENGINE_UUID_NAMESPACE

NOTIFICATIONS_STREAM = "notifications.outbound"


class NotifyPublisher:
    """Publishes SYSTEM-kind NotificationEvents to `notifications.outbound`."""

    def __init__(self, redis_client: redis.Redis) -> None:
        self._redis = redis_client

    async def system(
        self,
        *,
        command: str,
        emergency_event_id: str = "",
        venue: str = "",
        severity: NotificationSeverity = NotificationSeverity.NOTIFICATION_SEVERITY_INFO,
        payload_json: dict[str, Any] | str = "{}",
        title: str | None = None,
        body: str | None = None,
    ) -> str:
        """Emit a SYSTEM NotificationEvent wrapped in StreamEnvelope."""
        norm_venue = venue if venue in VALID_VENUES else ""
        seed = f"notify|system|{command}|{emergency_event_id}|{norm_venue}"
        event_id = (
            str(uuid.uuid5(ENGINE_UUID_NAMESPACE, seed))
            if emergency_event_id
            else str(uuid.uuid4())
        )
        resolved_title = title or f"Engine {command}"
        resolved_body = body or (
            f"Engine processed {command} for {norm_venue}"
            if norm_venue
            else f"Engine processed {command}"
        )

        event = NotificationEvent(
            event_id=event_id,
            timestamp_ms=int(time.time() * 1000),
            severity=severity,
            kind=NotificationKind.NOTIFICATION_KIND_SYSTEM,
            title=resolved_title,
            body=resolved_body,
            venue=norm_venue,  # type: ignore[arg-type]
            payload_json=payload_json,  # type: ignore[arg-type]
        )
        return await publish_envelope(self._redis, NOTIFICATIONS_STREAM, event)
