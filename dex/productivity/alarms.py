"""Persistent alarms service with natural-language time parsing."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from dex.storage.database import DatabaseManager
from dex.storage.models import Alarm


def parse_natural_time(expr: str, now: datetime | None = None) -> datetime:
    """Parse phrases like '7 AM', 'tomorrow at 6', 'tomorrow at 10 AM', 'in 30 minutes'."""
    ref = now or datetime.now().astimezone()
    low = expr.strip().lower()

    m_rel = re.search(r"in\s+(\d+)\s+(minute|minutes|min|mins|hour|hours|hr|hrs)", low)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        delta = timedelta(hours=val) if unit.startswith(("hour", "hr")) else timedelta(minutes=val)
        return ref + delta

    day_offset = 1 if "tomorrow" in low else 0
    m_clock = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", low)
    if m_clock:
        hour = int(m_clock.group(1))
        minute = int(m_clock.group(2) or 0)
        ampm = m_clock.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        target = ref.replace(hour=max(0, min(23, hour)), minute=max(0, min(59, minute)), second=0, microsecond=0)
        target += timedelta(days=day_offset)
        if day_offset == 0 and target <= ref:
            target += timedelta(days=1)
        return target

    return ref + timedelta(minutes=15)


class AlarmsService:
    """Creates, lists, cancels, and evaluates persistent alarms."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def set_alarm(self, when_expr: str, label: str = "DEX Alarm", now: datetime | None = None) -> Alarm:
        trigger_dt = parse_natural_time(when_expr, now=now)
        alarm = Alarm(label=label.strip() or "DEX Alarm", trigger_time=trigger_dt.isoformat(), enabled=True)
        alarm.id = self._db.add_alarm(alarm)
        return alarm

    def list_alarms(self, only_enabled: bool = False) -> list[Alarm]:
        return self._db.list_alarms(only_enabled=only_enabled)

    def cancel_alarm(self, alarm_id: int | None = None, query: str = "") -> bool:
        if alarm_id is not None:
            return self._db.delete_alarm(alarm_id)
        alarms = self.list_alarms(only_enabled=True)
        if not alarms:
            return False
        needle = query.strip().lower()
        for alarm in alarms:
            if not needle or needle in alarm.label.lower() or needle in alarm.trigger_time.lower():
                if alarm.id is not None:
                    return self._db.delete_alarm(alarm.id)
        if alarms[0].id is not None:
            return self._db.delete_alarm(alarms[0].id)
        return False

    def due_alarms(self, now: datetime | None = None) -> list[Alarm]:
        ref = now or datetime.now().astimezone()
        due: list[Alarm] = []
        for alarm in self.list_alarms(only_enabled=True):
            try:
                trig = datetime.fromisoformat(alarm.trigger_time)
                if trig.tzinfo is None:
                    trig = trig.replace(tzinfo=ref.tzinfo)
                if trig <= ref:
                    due.append(alarm)
            except ValueError:
                continue
        return due
