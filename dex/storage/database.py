"""Thread-safe SQLite database manager with schema migrations."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from dex.storage.models import (
    Alarm,
    AuditEvent,
    ConversationMessage,
    Note,
    PermissionRecord,
    Reminder,
    TaskRecord,
    utc_now_iso,
)


SCHEMA_VERSION = 1

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS permissions (
    capability TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK(state IN ('granted', 'denied', 'ask')),
    description TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    target TEXT NOT NULL,
    decision TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    source TEXT NOT NULL DEFAULT 'text',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_history (
    task_id TEXT PRIMARY KEY,
    instruction TEXT NOT NULL,
    status TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    current_step INTEGER NOT NULL DEFAULT 0,
    requires_confirmation INTEGER NOT NULL DEFAULT 0,
    dry_run INTEGER NOT NULL DEFAULT 0,
    result_summary TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alarms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    trigger_time TEXT NOT NULL,
    repeat_days TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT NOT NULL,
    remind_at TEXT NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


class DatabaseManager:
    """Manages SQLite persistence for DEX across threads."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire the database lock and wrap operations in a transaction."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def close(self) -> None:
        """Close the SQLite connection cleanly."""
        with self._lock:
            self._conn.close()

    # -- Settings --

    def set_setting(self, key: str, value: object) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), utc_now_iso()),
            )

    def get_setting(self, key: str, default: object = None) -> object:
        with self._lock:
            row = self._conn.execute(
                "SELECT value_json FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return default
            return json.loads(row["value_json"])

    # -- Permissions --

    def upsert_permission(self, record: PermissionRecord) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO permissions (capability, state, description, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(capability) DO UPDATE SET
                    state = excluded.state,
                    description = CASE
                        WHEN excluded.description != '' THEN excluded.description
                        ELSE permissions.description
                    END,
                    updated_at = excluded.updated_at
                """,
                (record.capability, record.state, record.description, record.updated_at),
            )

    def get_permission(self, capability: str) -> PermissionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT capability, state, description, updated_at FROM permissions WHERE capability = ?",
                (capability,),
            ).fetchone()
            if row is None:
                return None
            return PermissionRecord(
                capability=row["capability"],
                state=row["state"],
                description=row["description"],
                updated_at=row["updated_at"],
            )

    def list_permissions(self) -> list[PermissionRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT capability, state, description, updated_at FROM permissions ORDER BY capability"
            ).fetchall()
            return [
                PermissionRecord(
                    capability=r["capability"],
                    state=r["state"],
                    description=r["description"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    # -- Audit Logs --

    def add_audit_event(self, event: AuditEvent) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_logs (event_type, actor, target, decision, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_type,
                    event.actor,
                    event.target,
                    event.decision,
                    json.dumps(event.details),
                    event.created_at,
                ),
            )
            return int(cur.lastrowid)

    def list_audit_events(self, limit: int = 100) -> list[AuditEvent]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, event_type, actor, target, decision, details_json, created_at
                FROM audit_logs
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                AuditEvent(
                    id=r["id"],
                    event_type=r["event_type"],
                    actor=r["actor"],
                    target=r["target"],
                    decision=r["decision"],
                    details=json.loads(r["details_json"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    # -- Conversation History --

    def add_message(self, message: ConversationMessage) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO conversation_messages (role, content, language, source, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    message.role,
                    message.content,
                    message.language,
                    message.source,
                    message.created_at,
                ),
            )
            return int(cur.lastrowid)

    def list_messages(self, limit: int = 100) -> list[ConversationMessage]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, role, content, language, source, created_at
                FROM conversation_messages
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                ConversationMessage(
                    id=r["id"],
                    role=r["role"],
                    content=r["content"],
                    language=r["language"],
                    source=r["source"],
                    created_at=r["created_at"],
                )
                for r in reversed(rows)
            ]

    def clear_conversation_history(self) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM conversation_messages")

    # -- Task History --

    def upsert_task(self, task: TaskRecord) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO task_history (
                    task_id, instruction, status, steps_json, current_step,
                    requires_confirmation, dry_run, result_summary, error_message,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    steps_json = excluded.steps_json,
                    current_step = excluded.current_step,
                    requires_confirmation = excluded.requires_confirmation,
                    dry_run = excluded.dry_run,
                    result_summary = excluded.result_summary,
                    error_message = excluded.error_message,
                    updated_at = excluded.updated_at
                """,
                (
                    task.task_id,
                    task.instruction,
                    task.status,
                    task.steps_json,
                    task.current_step,
                    int(task.requires_confirmation),
                    int(task.dry_run),
                    task.result_summary,
                    task.error_message,
                    task.created_at,
                    task.updated_at,
                ),
            )

    def list_tasks(self, limit: int = 50) -> list[TaskRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT task_id, instruction, status, steps_json, current_step,
                       requires_confirmation, dry_run, result_summary, error_message,
                       created_at, updated_at
                FROM task_history
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                TaskRecord(
                    task_id=r["task_id"],
                    instruction=r["instruction"],
                    status=r["status"],
                    steps_json=r["steps_json"],
                    current_step=r["current_step"],
                    requires_confirmation=bool(r["requires_confirmation"]),
                    dry_run=bool(r["dry_run"]),
                    result_summary=r["result_summary"],
                    error_message=r["error_message"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def clear_task_history(self) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM task_history")

    def get_schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()
            return int(row["value"]) if row else 0

    # -- Notes --

    def add_note(self, note: Note) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO notes (title, content, tags, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (note.title, note.content, note.tags, note.created_at, note.updated_at),
            )
            return int(cur.lastrowid)

    def update_note(self, note_id: int, title: str, content: str, tags: str = "") -> bool:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE notes SET title = ?, content = ?, tags = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, content, tags, utc_now_iso(), note_id),
            )
            return cur.rowcount > 0

    def delete_note(self, note_id: int) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            return cur.rowcount > 0

    def list_notes(self, query: str = "", limit: int = 100) -> list[Note]:
        with self._lock:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = self._conn.execute(
                    """
                    SELECT id, title, content, tags, created_at, updated_at
                    FROM notes
                    WHERE title LIKE ? OR content LIKE ? OR tags LIKE ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, title, content, tags, created_at, updated_at
                    FROM notes
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [
                Note(
                    id=r["id"],
                    title=r["title"],
                    content=r["content"],
                    tags=r["tags"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    # -- Alarms --

    def add_alarm(self, alarm: Alarm) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO alarms (label, trigger_time, repeat_days, enabled, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (alarm.label, alarm.trigger_time, alarm.repeat_days, int(alarm.enabled), alarm.created_at),
            )
            return int(cur.lastrowid)

    def list_alarms(self, only_enabled: bool = False) -> list[Alarm]:
        with self._lock:
            sql = "SELECT id, label, trigger_time, repeat_days, enabled, created_at FROM alarms"
            if only_enabled:
                sql += " WHERE enabled = 1"
            sql += " ORDER BY id DESC"
            rows = self._conn.execute(sql).fetchall()
            return [
                Alarm(
                    id=r["id"],
                    label=r["label"],
                    trigger_time=r["trigger_time"],
                    repeat_days=r["repeat_days"],
                    enabled=bool(r["enabled"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def set_alarm_enabled(self, alarm_id: int, enabled: bool) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("UPDATE alarms SET enabled = ? WHERE id = ?", (int(enabled), alarm_id))
            return cur.rowcount > 0

    def delete_alarm(self, alarm_id: int) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM alarms WHERE id = ?", (alarm_id,))
            return cur.rowcount > 0

    # -- Reminders --

    def add_reminder(self, reminder: Reminder) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO reminders (message, remind_at, completed, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (reminder.message, reminder.remind_at, int(reminder.completed), reminder.created_at),
            )
            return int(cur.lastrowid)

    def list_reminders(self, include_completed: bool = False) -> list[Reminder]:
        with self._lock:
            sql = "SELECT id, message, remind_at, completed, created_at FROM reminders"
            if not include_completed:
                sql += " WHERE completed = 0"
            sql += " ORDER BY remind_at ASC, id DESC"
            rows = self._conn.execute(sql).fetchall()
            return [
                Reminder(
                    id=r["id"],
                    message=r["message"],
                    remind_at=r["remind_at"],
                    completed=bool(r["completed"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def complete_reminder(self, reminder_id: int, completed: bool = True) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("UPDATE reminders SET completed = ? WHERE id = ?", (int(completed), reminder_id))
            return cur.rowcount > 0

    def delete_reminder(self, reminder_id: int) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            return cur.rowcount > 0
