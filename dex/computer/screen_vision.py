"""Screen understanding using Gemini Vision with Accessibility tree fallback."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from dex.ai.gemini_client import GeminiClient
from dex.app.configuration import DexConfig
from dex.computer.accessibility import AccessibilityInspector
from dex.computer.screen_capture import ScreenCaptureService
from dex.security.permissions import PermissionManager

logger = logging.getLogger("dex.computer.screen_vision")


@dataclass(frozen=True, slots=True)
class ScreenExplanation:
    """Concise screen analysis result preserving original screen state."""

    summary: str
    active_window: str
    visible_controls: list[str]
    provider: str


class ScreenVisionAnalyzer:
    """Captures the screen non-destructively and explains visible content or errors."""

    def __init__(
        self,
        config: DexConfig,
        permissions: PermissionManager,
        capture: ScreenCaptureService,
        accessibility: AccessibilityInspector,
        gemini: GeminiClient,
    ) -> None:
        self._config = config
        self._permissions = permissions
        self._capture = capture
        self._accessibility = accessibility
        self._gemini = gemini

    def explain_screen(self, question: str = "What is on my screen?") -> ScreenExplanation:
        snapshot = self._capture.capture()

        visible_controls: list[str] = []
        if self._permissions.get_state("accessibility") != "denied":
            try:
                visible_controls = [f"{e.name} ({e.role})" for e in self._accessibility.list_elements(max_items=20)]
            except Exception:
                visible_controls = []

        vision_err = ""
        if self._permissions.get_state("cloud_ai") != "denied" and self._gemini.is_configured:
            prompt = (
                f"User question: {question}\n"
                f"Active window title: {snapshot.active_window or 'Unknown'}\n"
                f"Detected accessibility controls: {', '.join(visible_controls[:12]) or 'none'}\n"
                "Describe clearly what is visible on the user's screen right now: identify the open "
                "application(s), main content or text shown, any visible buttons/inputs/errors, and "
                "directly answer the user's question in 3-5 clear sentences."
            )
            try:
                answer = self._gemini.analyze_image(snapshot.png_bytes, prompt)
                if answer:
                    return ScreenExplanation(
                        summary=answer,
                        active_window=snapshot.active_window,
                        visible_controls=visible_controls,
                        provider="gemini_vision",
                    )
            except Exception as exc:
                vision_err = str(exc)
                logger.warning("Gemini Vision failed, using accessibility summary fallback: %s", exc)

        controls_text = ", ".join(visible_controls[:8]) if visible_controls else "no named accessibility controls exposed"
        win_label = snapshot.active_window or "Desktop"
        fallback_note = f" (Gemini Vision unavailable: {vision_err})" if vision_err else ""
        fallback_summary = (
            f"Active window: {win_label} ({snapshot.width}x{snapshot.height}). "
            f"Visible controls: {controls_text}.{fallback_note}"
        )
        return ScreenExplanation(
            summary=fallback_summary,
            active_window=snapshot.active_window,
            visible_controls=visible_controls,
            provider="accessibility_fallback",
        )
