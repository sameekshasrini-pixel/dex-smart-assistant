"""Confidence evaluation and clarification prompt generation."""

from __future__ import annotations

from dataclasses import dataclass

from dex.ai.schema import IntentResult


@dataclass(frozen=True, slots=True)
class ConfidenceAssessment:
    """Decision on whether to execute an intent plan or ask the user for clarification."""

    executable: bool
    confidence: float
    threshold: float
    clarification_question: str = ""


class ConfidenceEvaluator:
    """Enforces confidence thresholds so DEX asks instead of guessing on ambiguous commands."""

    def __init__(self, threshold: float = 0.72) -> None:
        self.threshold = max(0.3, min(0.98, threshold))

    def evaluate(self, result: IntentResult) -> ConfidenceAssessment:
        if result.needs_clarification:
            return ConfidenceAssessment(
                executable=False,
                confidence=result.confidence,
                threshold=self.threshold,
                clarification_question=result.clarification_question
                or f"Could you clarify what you want me to do for '{result.instruction}'?",
            )

        if not result.actions:
            return ConfidenceAssessment(
                executable=False,
                confidence=result.confidence,
                threshold=self.threshold,
                clarification_question=f"I didn't catch a clear action in '{result.instruction}'. What would you like me to do?",
            )

        min_conf = min(a.confidence for a in result.actions)
        if min_conf < self.threshold:
            first = result.actions[0]
            return ConfidenceAssessment(
                executable=False,
                confidence=min_conf,
                threshold=self.threshold,
                clarification_question=(
                    f"I'm only {int(min_conf * 100)}% sure you meant '{first.intent.replace('_', ' ')}'. "
                    "Please confirm or rephrase your instruction."
                ),
            )

        return ConfidenceAssessment(
            executable=True,
            confidence=min_conf,
            threshold=self.threshold,
        )
