"""Tests for SQLite storage, permissions, and audit logging."""

from __future__ import annotations

from pathlib import Path

import pytest

from dex.security.audit_log import AuditLogger
from dex.security.permissions import PermissionManager
from dex.storage.database import DatabaseManager
from dex.storage.models import ConversationMessage, TaskRecord


def test_database_schema_and_history(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "dex.db")
    try:
        assert db.get_schema_version() == 1

        db.add_message(ConversationMessage(role="user", content="Hey DEX", language="en"))
        db.add_message(ConversationMessage(role="assistant", content="Listening.", language="en"))
        msgs = db.list_messages()
        assert len(msgs) == 2
        assert msgs[0].content == "Hey DEX"

        db.upsert_task(
            TaskRecord(
                task_id="task-001",
                instruction="Open Notepad",
                status="Completed",
                result_summary="Done",
            )
        )
        tasks = db.list_tasks()
        assert len(tasks) == 1
        assert tasks[0].task_id == "task-001"

        db.clear_conversation_history()
        db.clear_task_history()
        assert db.list_messages() == []
        assert db.list_tasks() == []
    finally:
        db.close()


def test_permissions_and_restricted_policy(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "dex.db")
    try:
        audit = AuditLogger(db)
        perms = PermissionManager(db, audit)

        assert perms.get_state("microphone") == "ask"
        assert perms.is_allowed("microphone") is False

        perms.set_state("microphone", "granted")
        assert perms.is_allowed("microphone") is True

        assert perms.is_restricted("make_payment") is True
        assert perms.get_state("make_payment") == "denied"

        with pytest.raises(ValueError):
            perms.set_state("make_payment", "granted")

        events = audit.recent()
        assert len(events) >= 2
        assert any(e.event_type == "permission_change_blocked" for e in events)
    finally:
        db.close()
