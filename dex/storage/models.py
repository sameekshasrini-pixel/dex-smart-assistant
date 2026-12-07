"""Data models persisted by DEX in SQLite."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class ConversationMessage:
    """Single message in the user-DEX conversation log."""

    role: str  # "user" | "assistant" | "system"
    content: str
    language: str = "en"
    source: str = "text"  # "voice" | "text"
    created_at: str = field(default_factory=utc_now_iso)
    id: int | None = None


@dataclass(slots=True)
class TaskRecord:
    """Persisted multi-step or single-step task record."""

    task_id: str
    instruction: str
    status: str  # Pending, Planning, Waiting for confirmation, Running, Paused, Completed, Failed, Cancelled
    steps_json: str = "[]"
    current_step: int = 0
    requires_confirmation: bool = False
    dry_run: bool = False
    result_summary: str = ""
    error_message: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)


@dataclass(slots=True)
class PermissionRecord:
    """User permission decision for a DEX capability."""

    capability: str
    state: str  # "granted" | "denied" | "ask"
    description: str = ""
    updated_at: str = field(default_factory=utc_now_iso)


@dataclass(slots=True)
class AuditEvent:
    """Immutable audit log record for security-relevant actions."""

    event_type: str
    actor: str
    target: str
    decision: str  # "allowed" | "confirmed" | "denied" | "blocked" | "error"
    details: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)
    id: int | None = None


@dataclass(slots=True)
class Note:
    """Local productivity note."""

    title: str
    content: str
    tags: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    id: int | None = None


@dataclass(slots=True)
class Alarm:
    """Persistent alarm entry."""

    label: str
    trigger_time: str  # ISO-8601 or HH:MM
    repeat_days: str = ""
    enabled: bool = True
    created_at: str = field(default_factory=utc_now_iso)
    id: int | None = None


@dataclass(slots=True)
class Reminder:
    """Persistent reminder entry."""

    message: str
    remind_at: str  # ISO-8601
    completed: bool = False
    created_at: str = field(default_factory=utc_now_iso)
    id: int | None = None
