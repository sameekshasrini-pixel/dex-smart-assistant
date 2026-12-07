"""Data models for multi-step task planning, execution, confirmation, and recovery."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum

from dex.ai.schema import TypedAction
from dex.storage.models import TaskRecord, utc_now_iso


class TaskStatus(str, Enum):
    """Task execution states from PRD Section 6.2."""

    PENDING = "Pending"
    PLANNING = "Planning"
    WAITING_FOR_CONFIRMATION = "Waiting for confirmation"
    RUNNING = "Running"
    PAUSED = "Paused"
    COMPLETED = "Completed"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


@dataclass(slots=True)
class TaskStep:
    """Single executable step inside a compound TaskPlan."""

    step_index: int
    action: TypedAction
    status: str = "pending"  # pending | running | completed | failed | skipped | waiting_confirmation
    requires_confirmation: bool = False
    confirmation_prompt: str = ""
    confirmed: bool = False
    result: str = ""
    error: str = ""
    retries: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "step_index": self.step_index,
            "intent": self.action.intent,
            "args": self.action.args,
            "description": self.action.description,
            "status": self.status,
            "requires_confirmation": self.requires_confirmation,
            "confirmed": self.confirmed,
            "result": self.result,
            "error": self.error,
            "retries": self.retries,
        }


@dataclass(slots=True)
class TaskPlan:
    """Full structured multi-step task plan with recovery and persistence support."""

    task_id: str
    instruction: str
    steps: list[TaskStep] = field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING
    current_step: int = 0
    requires_confirmation: bool = False
    retry_count: int = 0
    result: str = ""
    error: str = ""
    dry_run: bool = False
    created_at: str = field(default_factory=utc_now_iso)

    def to_task_record(self) -> TaskRecord:
        return TaskRecord(
            task_id=self.task_id,
            instruction=self.instruction,
            status=self.status.value,
            steps_json=json.dumps([s.to_dict() for s in self.steps]),
            current_step=self.current_step,
            requires_confirmation=self.requires_confirmation,
            dry_run=self.dry_run,
            result_summary=self.result,
            error_message=self.error,
            created_at=self.created_at,
            updated_at=utc_now_iso(),
        )
