"""Visual and accessibility-first UI target detection with ambiguity & staleness checks."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from dex.ai.gemini_client import GeminiClient
from dex.app.configuration import DexConfig
from dex.computer.accessibility import AccessibilityInspector, UIElement
from dex.computer.screen_capture import ScreenCaptureService
from dex.security.permissions import PermissionManager

logger = logging.getLogger("dex.computer.target_detection")


@dataclass(frozen=True, slots=True)
class TargetLookupResult:
    """Result of locating an interactive UI target on screen."""

    found: bool
    ambiguous: bool
    candidates: list[UIElement]
    layout_signature: str
    message: str


class TargetDetector:
    """Prefers Accessibility/UIA elements first, falling back to Gemini Vision target detection."""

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

    def find_target(self, target_query: str) -> TargetLookupResult:
        snapshot = self._capture.capture()

        # 1. Accessibility / UI Automation first (PRD Section 5.2)
        if self._config.computer.prefer_accessibility_api and self._permissions.get_state("accessibility") != "denied":
            try:
                matches = self._accessibility.find_matching_elements(target_query)
                if len(matches) == 1:
                    elem = matches[0]
                    return TargetLookupResult(
                        found=True,
                        ambiguous=False,
                        candidates=matches,
                        layout_signature=snapshot.layout_signature,
                        message=f"Found '{elem.name}' via accessibility at ({elem.center_x}, {elem.center_y}).",
                    )
                if len(matches) > 1:
                    return TargetLookupResult(
                        found=True,
                        ambiguous=True,
                        candidates=matches,
                        layout_signature=snapshot.layout_signature,
                        message=f"Found {len(matches)} matching targets for '{target_query}'. Please clarify which one.",
                    )
            except Exception as exc:
                logger.debug("Accessibility target lookup failed: %s", exc)

        # 2. Gemini Vision fallback for visual target detection (using explicit 0-1000 normalized coords)
        if self._permissions.get_state("cloud_ai") != "denied" and self._gemini.is_configured:
            prompt = (
                f"Locate the UI element matching '{target_query}' in this {snapshot.width}x{snapshot.height} screenshot. "
                "Return JSON with normalized 0-1000 coordinates (x_1000 from 0=left to 1000=right, y_1000 from 0=top to 1000=bottom): "
                '{"matches": [{"name": "...", "role": "button|input|link|icon", '
                '"x_1000": int, "y_1000": int, "w_1000": int, "h_1000": int, "confidence": float}]}'
            )
            try:
                raw = self._gemini.analyze_image(snapshot.png_bytes, prompt, json_mode=True)
                data = json.loads(raw)
                vision_elems: list[UIElement] = []
                for m in data.get("matches", []):
                    if not isinstance(m, dict):
                        continue
                    if "x_1000" in m and "y_1000" in m:
                        cx = int(round((float(m["x_1000"]) / 1000.0) * snapshot.width))
                        cy = int(round((float(m["y_1000"]) / 1000.0) * snapshot.height))
                        w = max(24, int(round((float(m.get("w_1000", 24)) / 1000.0) * snapshot.width)))
                        h = max(24, int(round((float(m.get("h_1000", 24)) / 1000.0) * snapshot.height)))
                        vx, vy = max(0, cx - w // 2), max(0, cy - h // 2)
                    else:
                        vx, vy = int(m.get("x", 0)), int(m.get("y", 0))
                        w, h = int(m.get("width", 24)), int(m.get("height", 24))
                    vision_elems.append(
                        UIElement(
                            name=str(m.get("name", target_query)),
                            role=str(m.get("role", "visual_target")),
                            x=vx,
                            y=vy,
                            width=w,
                            height=h,
                            source="vision",
                            confidence=float(m.get("confidence", 0.78)),
                        )
                    )
                if vision_elems:
                    return TargetLookupResult(
                        found=True,
                        ambiguous=len(vision_elems) > 1,
                        candidates=vision_elems,
                        layout_signature=snapshot.layout_signature,
                        message=f"Located '{target_query}' visually.",
                    )
            except Exception as exc:
                logger.debug("Vision target detection failed: %s", exc)

        return TargetLookupResult(
            found=False,
            ambiguous=False,
            candidates=[],
            layout_signature=snapshot.layout_signature,
            message=f"Target '{target_query}' was not found on the current screen.",
        )
