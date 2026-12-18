"""Persistent reminders service and lightweight due-item checker."""

from __future__ import annotations

import re
from datetime import datetime

from dex.productivity.alarms import parse_natural_time
from dex.storage.database import DatabaseManager
from dex.storage.models import Reminder


class RemindersService:
    """Manages persistent reminders across restarts."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def create_from_text(self, text: str, now: datetime | None = None) -> Reminder:
        cleaned = text.strip()
        time_match = re.search(
            r"\b((?:tomorrow\s+at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)|in\s+\d+\s+(?:minutes?|mins?|hours?|hrs?))\b",
            cleaned,
            flags=re.IGNORECASE,
        )
        when_expr = time_match.group(1) if time_match else "in 30 minutes"
        msg = cleaned
        if time_match:
            prefix = re.sub(
                r"(?:^|\s+)\bat\b\s*$",
                "",
                cleaned[: time_match.start()],
                flags=re.IGNORECASE,
            )
            raw_msg = f"{prefix} {cleaned[time_match.end() :]}"
            raw_msg = re.sub(r"\s+\bat\b\s*$", "", raw_msg, flags=re.IGNORECASE)
            msg = re.sub(r"\s+", " ", raw_msg).strip(" ,.-")
        msg = re.sub(r"^(?:to|about)\s+", "", msg, flags=re.IGNORECASE).strip() or cleaned

        remind_dt = parse_natural_time(when_expr, now=now)
        reminder = Reminder(message=msg, remind_at=remind_dt.isoformat(), completed=False)
        reminder.id = self._db.add_reminder(reminder)
        return reminder

    def list_reminders(self, include_completed: bool = False) -> list[Reminder]:
        return self._db.list_reminders(include_completed=include_completed)

    def cancel_reminder(self, reminder_id: int | None = None, query: str = "") -> bool:
        if reminder_id is not None:
            return self._db.delete_reminder(reminder_id)
        items = self.list_reminders(include_completed=False)
        if not items:
            return False
        needle = query.strip().lower()
        for item in items:
            if not needle or needle in item.message.lower():
                if item.id is not None:
                    return self._db.delete_reminder(item.id)
        return False

    def complete_reminder(self, reminder_id: int) -> bool:
        return self._db.complete_reminder(reminder_id, True)

    def due_reminders(self, now: datetime | None = None) -> list[Reminder]:
        ref = now or datetime.now().astimezone()
        due: list[Reminder] = []
        for rem in self.list_reminders(include_completed=False):
            try:
                trig = datetime.fromisoformat(rem.remind_at)
                if trig.tzinfo is None:
                    trig = trig.replace(tzinfo=ref.tzinfo)
                if trig <= ref:
                    due.append(rem)
            except ValueError:
                continue
        return due
