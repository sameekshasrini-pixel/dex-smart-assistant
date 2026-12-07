"""Cross-platform controlled mouse actions with stale-coordinate & permission protection."""

from __future__ import annotations

import ctypes
import logging
import shutil
import subprocess
import sys

from dex.computer.screen_capture import ScreenCaptureService
from dex.platforms.base import PlatformAdapter
from dex.security.permissions import PermissionManager

logger = logging.getLogger("dex.computer.mouse")


class MouseController:
    """Performs move, click, double-click, right-click, scroll, and drag-and-drop safely."""

    def __init__(
        self,
        platform: PlatformAdapter,
        permissions: PermissionManager,
        capture: ScreenCaptureService,
        simulate: bool = False,
    ) -> None:
        self._platform = platform
        self._permissions = permissions
        self._capture = capture
        self.simulate = simulate
        self.action_log: list[dict[str, object]] = []

    def _ensure_permitted(self) -> None:
        if self._permissions.get_state("keyboard_mouse") == "denied":
            raise PermissionError("Keyboard/Mouse control is denied in Permissions Centre.")

    def _ensure_fresh_layout(self, expected_layout_signature: str | None) -> None:
        if not expected_layout_signature:
            return
        current_sig = self._capture.current_layout_signature()
        if current_sig != expected_layout_signature:
            raise RuntimeError(
                "Screen layout changed since target detection; refusing to click stale coordinates."
            )

    def move(self, x: int, y: int) -> None:
        self._ensure_permitted()
        self.action_log.append({"action": "move", "x": x, "y": y})
        if self.simulate:
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.moveTo(x, y, duration=0.12)
            return
        except Exception:
            pass
        if sys.platform == "win32":
            ctypes.windll.user32.SetCursorPos(int(x), int(y))

    def click(
        self,
        x: int,
        y: int,
        expected_layout_signature: str | None = None,
        button: str = "left",
        clicks: int = 1,
    ) -> None:
        self._ensure_permitted()
        self._ensure_fresh_layout(expected_layout_signature)
        self.move(x, y)
        self.action_log.append({"action": "click", "x": x, "y": y, "button": button, "clicks": clicks})
        if self.simulate:
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.click(x=x, y=y, clicks=clicks, button=button)
            return
        except Exception:
            pass

        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            down_flag, up_flag = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)
            for _ in range(clicks):
                user32.mouse_event(down_flag, 0, 0, 0, 0)
                user32.mouse_event(up_flag, 0, 0, 0, 0)
        elif sys.platform == "darwin":
            osascript = shutil.which("osascript") or "/usr/bin/osascript"
            subprocess.run(
                [osascript, "-e", f'tell application "System Events" to click at {{{x}, {y}}}'],
                capture_output=True,
                check=False,
            )

    def double_click(self, x: int, y: int, expected_layout_signature: str | None = None) -> None:
        self.click(x, y, expected_layout_signature=expected_layout_signature, button="left", clicks=2)

    def right_click(self, x: int, y: int, expected_layout_signature: str | None = None) -> None:
        self.click(x, y, expected_layout_signature=expected_layout_signature, button="right", clicks=1)

    def scroll(self, clicks: int = -3) -> None:
        self._ensure_permitted()
        self.action_log.append({"action": "scroll", "clicks": clicks})
        if self.simulate:
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.scroll(clicks)
            return
        except Exception:
            pass
        if sys.platform == "win32":
            # MOUSEEVENTF_WHEEL = 0x0800, 120 units per notch
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, int(clicks) * 120, 0)

    def drag_drop(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        expected_layout_signature: str | None = None,
    ) -> None:
        self._ensure_permitted()
        self._ensure_fresh_layout(expected_layout_signature)
        self.move(start_x, start_y)
        self.action_log.append(
            {"action": "drag_drop", "start": (start_x, start_y), "end": (end_x, end_y)}
        )
        if self.simulate:
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.dragTo(end_x, end_y, duration=0.25, button="left")
            return
        except Exception:
            pass
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            user32.SetCursorPos(int(end_x), int(end_y))
            user32.mouse_event(0x0004, 0, 0, 0, 0)
