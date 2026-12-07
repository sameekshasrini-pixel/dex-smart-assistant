"""Structured multi-step TaskPlanner converting IntentResult into TaskPlan."""

from __future__ import annotations

import uuid

from dex.ai.schema import IntentResult
from dex.automation.confirmations import ConfirmationCoordinator
from dex.automation.models import TaskPlan, TaskStatus, TaskStep


class TaskPlanner:
    """Builds verifiable multi-step TaskPlans with confirmation metadata."""

    def __init__(self, confirmations: ConfirmationCoordinator) -> None:
        self._confirmations = confirmations

    def create_plan(self, intent_result: IntentResult, dry_run: bool = False) -> TaskPlan:
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        plan = TaskPlan(
            task_id=task_id,
            instruction=intent_result.instruction,
            status=TaskStatus.PLANNING,
            dry_run=dry_run,
        )
        steps: list[TaskStep] = []
        any_confirm = False
        for idx, action in enumerate(intent_result.actions):
            needs_conf = self._confirmations.needs_confirmation(action)
            prompt = self._confirmations.build_prompt(action) if needs_conf else ""
            if needs_conf:
                any_confirm = True
            steps.append(
                TaskStep(
                    step_index=idx,
                    action=action,
                    requires_confirmation=needs_conf,
                    confirmation_prompt=prompt,
                )
            )
        plan.steps = steps
        plan.requires_confirmation = any_confirm
        plan.status = TaskStatus.PENDING
        return plan
