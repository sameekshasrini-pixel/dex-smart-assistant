"""Cross-platform system controls for volume adjustment and saving desktop screenshots."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from dex.computer.screen_capture import ScreenCaptureService


def adjust_system_volume(
    platform_os: str,
    action: str,
    level: int | None = None,
    steps: int = 5,
    simulate: bool = False,
) -> str:
    """Adjust or mute system audio volume across Windows and macOS."""
    act = action.strip().lower()
    if simulate:
        if act == "set" and level is not None:
            return f"Set system volume to {max(0, min(100, int(level)))}%."
        return f"Adjusted system volume ({act})."

    if platform_os == "windows" or sys.platform == "win32":
        user32 = ctypes.windll.user32
        VK_VOLUME_MUTE = 0xAD
        VK_VOLUME_DOWN = 0xAE
        VK_VOLUME_UP = 0xAF

        def _tap(vk: int, count: int = 1) -> None:
            for _ in range(count):
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, 2, 0)
                time.sleep(0.01)

        if act in ("mute", "unmute"):
            _tap(VK_VOLUME_MUTE, 1)
            return "Toggled system mute."
        if act == "set" and level is not None:
            pct = max(0, min(100, int(level)))
            _tap(VK_VOLUME_DOWN, 50)
            if pct > 0:
                _tap(VK_VOLUME_UP, max(1, pct // 2))
            return f"Set system volume to ~{pct}%."
        if act == "up":
            _tap(VK_VOLUME_UP, max(1, int(steps)))
            return "Increased system volume."
        _tap(VK_VOLUME_DOWN, max(1, int(steps)))
        return "Decreased system volume."

    if platform_os == "macos" or sys.platform == "darwin":
        osascript = shutil.which("osascript") or "/usr/bin/osascript"
        if act == "mute":
            subprocess.run([osascript, "-e", "set volume with output muted"], capture_output=True, check=False)
            return "Muted system volume."
        if act == "unmute":
            subprocess.run([osascript, "-e", "set volume without output muted"], capture_output=True, check=False)
            return "Unmuted system volume."
        if act == "set" and level is not None:
            pct = max(0, min(100, int(level)))
            subprocess.run([osascript, "-e", f"set volume output volume {pct}"], capture_output=True, check=False)
            return f"Set system volume to {pct}%."
        delta = 15 if act == "up" else -15
        script = (
            "set cur to output volume of (get volume settings)\n"
            f"set volume output volume (cur + ({delta}))"
        )
        subprocess.run([osascript, "-e", script], capture_output=True, check=False)
        return "Increased system volume." if act == "up" else "Decreased system volume."

    raise RuntimeError(f"System volume control is unsupported on {platform_os}.")


def resolve_screenshots_dir() -> Path:
    """Resolve the OS Pictures/Screenshots folder (respecting Windows OneDrive Known Folders)."""
    pictures_dir = Path.home() / "Pictures"
    if sys.platform == "win32":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                raw_val, _ = winreg.QueryValueEx(key, "My Pictures")
                if raw_val:
                    expanded = Path(os.path.expandvars(str(raw_val)))
                    if expanded.exists():
                        pictures_dir = expanded
        except Exception:
            onedrive_pics = Path.home() / "OneDrive" / "Pictures"
            if onedrive_pics.exists():
                pictures_dir = onedrive_pics
    return pictures_dir / "Screenshots"


def save_desktop_screenshot(
    capture: ScreenCaptureService,
    filename: str = "",
    output_dir: Path | None = None,
) -> Path:
    """Capture the screen and save it as a PNG file under Pictures/Screenshots."""
    snap = capture.capture()
    base_dir = output_dir or resolve_screenshots_dir()
    base_dir.mkdir(parents=True, exist_ok=True)
    clean_name = filename.strip()
    if clean_name:
        if not clean_name.lower().endswith(".png"):
            clean_name += ".png"
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        clean_name = f"dex_screenshot_{stamp}.png"
    dest = base_dir / clean_name
    dest.write_bytes(snap.png_bytes)
    return dest
