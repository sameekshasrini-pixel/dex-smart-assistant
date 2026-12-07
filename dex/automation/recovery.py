"""Failure recovery helpers that preserve completed steps and prevent duplicate execution."""

from __future__ import annotations

from dex.automation.models import TaskPlan, TaskStatus


class TaskRecoveryManager:
    """Handles step failures cleanly without repeating already completed steps."""

    @staticmethod
    def mark_step_failed(plan: TaskPlan, step_index: int, error_message: str) -> TaskPlan:
        plan.status = TaskStatus.FAILED
        plan.error = error_message
        for step in plan.steps:
            if step.step_index == step_index:
                step.status = "failed"
                step.error = error_message
            elif step.step_index > step_index and step.status == "pending":
                step.status = "skipped"
        completed_count = sum(1 for s in plan.steps if s.status == "completed")
        plan.result = (
            f"Stopped at step {step_index + 1} ({error_message}). "
            f"Preserved {completed_count} completed step(s)."
        )
        return plan

    @staticmethod
    def prepare_resume(plan: TaskPlan) -> int:
        """Reset failed/skipped steps from the failure point onward while keeping completed steps intact."""
        resume_idx = len(plan.steps)
        for step in plan.steps:
            if step.status in ("failed", "skipped", "waiting_confirmation", "pending"):
                if step.step_index < resume_idx:
                    resume_idx = step.step_index
                step.status = "pending"
                step.error = ""
        plan.status = TaskStatus.PENDING
        plan.error = ""
        plan.current_step = resume_idx
        return resume_idx
