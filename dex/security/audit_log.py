"""Audit logging helper for security, permissions, and task actions."""

from __future__ import annotations

import logging
from typing import Any

from dex.storage.database import DatabaseManager
from dex.storage.models import AuditEvent

logger = logging.getLogger("dex.security.audit")


class AuditLogger:
    """Persists immutable security and execution audit events."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def record(
        self,
        event_type: str,
        actor: str,
        target: str,
        decision: str,
        details: dict[str, Any] | None = None,
    ) -> int:
        """Write an audit event to SQLite and emit a structured info log."""
        event = AuditEvent(
            event_type=event_type,
            actor=actor,
            target=target,
            decision=decision,
            details=details or {},
        )
        event_id = self._db.add_audit_event(event)
        logger.info(
            "AUDIT[%s] actor=%s target=%s decision=%s",
            event_type,
            actor,
            target,
            decision,
        )
        return event_id

    def recent(self, limit: int = 100) -> list[AuditEvent]:
        """Return recent audit events ordered newest first."""
        return self._db.list_audit_events(limit=limit)
