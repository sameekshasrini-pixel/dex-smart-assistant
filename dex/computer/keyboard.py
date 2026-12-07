"""Cross-platform keyboard input and OS-modifier shortcut controller."""

from __future__ import annotations

import ctypes
import logging
import shutil
import subprocess
import sys
import time

from dex.platforms.base import PlatformAdapter
from dex.security.permissions import PermissionManager

logger = logging.getLogger("dex.computer.keyboard")

_WIN_VK: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "escape": 0x1B,
    "esc": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "home": 0x24,
    "end": 0x23,
    "page_up": 0x21,
    "page_down": 0x22,
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "space": 0x20,
    "add": 0x6B,
    "subtract": 0x6D,
    "multiply": 0x6A,
    "divide": 0x6F,
    "decimal": 0x6E,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
}


class KeyboardController:
    """Handles typing, navigation keys, and Windows Ctrl / macOS Command shortcuts."""

    def __init__(
        self,
        platform: PlatformAdapter,
        permissions: PermissionManager,
        simulate: bool = False,
    ) -> None:
        self._platform = platform
        self._permissions = permissions
        self.simulate = simulate
        self.action_log: list[dict[str, object]] = []

    @property
    def primary_modifier(self) -> str:
        return self._platform.primary_modifier  # 'ctrl' or 'command'

    def _ensure_permitted(self) -> None:
        if self._permissions.get_state("keyboard_mouse") == "denied":
            raise PermissionError("Keyboard/Mouse control is denied in Permissions Centre.")

    def type_text(self, text: str) -> None:
        """Type text explicitly into the focused application (never called implicitly on mic transcript)."""
        self._ensure_permitted()
        self.action_log.append({"action": "type_text", "length": len(text), "text": text})
        if self.simulate or not text:
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.write(text, interval=0.015)
            return
        except Exception:
            pass

        if sys.platform == "win32":
            # Send Unicode characters via keybd_event/SendInput or PowerShell SendKeys fallback
            self._windows_type_unicode(text)
        elif sys.platform == "darwin":
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            osascript = shutil.which("osascript") or "/usr/bin/osascript"
            subprocess.run(
                [osascript, "-e", f'tell application "System Events" to keystroke "{escaped}"'],
                capture_output=True,
                check=False,
            )

    def press_key(self, key: str) -> None:
        self._ensure_permitted()
        norm = key.strip().lower()
        if not norm:
            return
        self.action_log.append({"action": "press_key", "key": norm})
        if self.simulate:
            return
        # On Windows, send media hardware keys and numpad math operators via Win32 keybd_event directly
        if sys.platform == "win32" and norm in (
            "media_play_pause",
            "media_next",
            "media_prev",
            "media_stop",
            "add",
            "subtract",
            "multiply",
            "divide",
            "decimal",
        ):
            vk = _WIN_VK.get(norm)
            if vk is not None:
                user32 = ctypes.windll.user32
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, 2, 0)
                return
        try:
            import pyautogui  # type: ignore[import-not-found]

            pg_map = {
                "media_play_pause": "playpause",
                "media_next": "nexttrack",
                "media_prev": "prevtrack",
                "media_stop": "stop",
            }
            pyautogui.press(pg_map.get(norm, norm))
            return
        except Exception:
            pass

        if sys.platform == "win32":
            vk = _WIN_VK.get(norm)
            if vk is None and len(norm) == 1:
                vk = ord(norm.upper())
            if vk is not None:
                user32 = ctypes.windll.user32
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, 2, 0)
        elif sys.platform == "darwin":
            osascript = shutil.which("osascript") or "/usr/bin/osascript"
            subprocess.run(
                [osascript, "-e", f'tell application "System Events" to keystroke "{norm}"'],
                capture_output=True,
                check=False,
            )

    def hotkey(self, *keys: str) -> list[str]:
        """Execute a key combination, resolving 'primary' to Ctrl (Windows) or Command (macOS)."""
        self._ensure_permitted()
        resolved = [
            self.primary_modifier if k.lower() in ("primary", "mod", "ctrl_or_cmd") else k.lower()
            for k in keys
        ]
        self.action_log.append({"action": "hotkey", "keys": resolved})
        if self.simulate:
            return resolved

        try:
            import pyautogui  # type: ignore[import-not-found]

            pg_keys = ["command" if k == "command" else k for k in resolved]
            pyautogui.hotkey(*pg_keys)
            return resolved
        except Exception:
            pass

        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            vks = [_WIN_VK.get(k, ord(k.upper()) if len(k) == 1 else 0) for k in resolved]
            vks = [v for v in vks if v]
            for vk in vks:
                user32.keybd_event(vk, 0, 0, 0)
                time.sleep(0.015)
            time.sleep(0.025)
            for vk in reversed(vks):
                user32.keybd_event(vk, 0, 2, 0)
                time.sleep(0.01)
        elif sys.platform == "darwin":
            osascript = shutil.which("osascript") or "/usr/bin/osascript"
            key_char = resolved[-1]
            mods = [m for m in resolved[:-1]]
            mod_clauses = []
            for m in mods:
                if m == "command":
                    mod_clauses.append("command down")
                elif m == "shift":
                    mod_clauses.append("shift down")
                elif m == "alt":
                    mod_clauses.append("option down")
                elif m == "ctrl":
                    mod_clauses.append("control down")
            using = f" using {{{', '.join(mod_clauses)}}}" if mod_clauses else ""
            subprocess.run(
                [osascript, "-e", f'tell application "System Events" to keystroke "{key_char}"{using}'],
                capture_output=True,
                check=False,
            )
        return resolved

    # Standard cross-platform shortcut helpers (Section 5.4)
    def copy(self) -> list[str]:
        return self.hotkey("primary", "c")

    def paste(self) -> list[str]:
        return self.hotkey("primary", "v")

    def cut(self) -> list[str]:
        return self.hotkey("primary", "x")

    def undo(self) -> list[str]:
        return self.hotkey("primary", "z")

    def redo(self) -> list[str]:
        if self.primary_modifier == "command":
            return self.hotkey("primary", "shift", "z")
        return self.hotkey("primary", "y")

    def select_all(self) -> list[str]:
        return self.hotkey("primary", "a")

    def save(self) -> list[str]:
        return self.hotkey("primary", "s")

    def save_as(self) -> list[str]:
        return self.hotkey("primary", "shift", "s")

    def new_tab(self) -> list[str]:
        return self.hotkey("primary", "t")

    def close_tab(self) -> list[str]:
        return self.hotkey("primary", "w")

    def reopen_tab(self) -> list[str]:
        return self.hotkey("primary", "shift", "t")

    def switch_tab(self) -> list[str]:
        return self.hotkey("ctrl", "tab")

    def find_in_page(self) -> list[str]:
        return self.hotkey("primary", "f")

    def refresh(self) -> list[str]:
        return self.hotkey("primary", "r")

    @staticmethod
    def _windows_type_unicode(text: str) -> None:
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [
                ("uMsg", ctypes.c_ulong),
                ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort),
            ]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]

        KEYEVENTF_UNICODE = 0x0004
        KEYEVENTF_KEYUP = 0x0002
        for ch in text:
            code = ord(ch)
            down = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, None)))
            up = INPUT(type=1, union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None)))
            ctypes.windll.user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
            ctypes.windll.user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
            time.sleep(0.012)
