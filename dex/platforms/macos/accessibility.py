"""macOS Accessibility (AXUIElement / System Events) and active window inspection helpers."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from typing import Any

logger = logging.getLogger("dex.platforms.macos.accessibility")


def get_active_window_title_macos() -> str:
    """Return the frontmost application / window title on macOS via AppleScript."""
    if sys.platform != "darwin":
        return ""
    osascript = shutil.which("osascript") or "/usr/bin/osascript"
    script = (
        'tell application "System Events" to get name of first application process whose frontmost is true'
    )
    try:
        proc = subprocess.run([osascript, "-e", script], capture_output=True, text=True, timeout=3, check=False)
        return proc.stdout.strip()
    except Exception:
        return ""


def focus_window_macos(app_name: str) -> bool:
    """Activate a macOS application by name using AppleScript."""
    if sys.platform != "darwin":
        return False
    target = app_name.strip()
    if not target:
        return False
    osascript = shutil.which("osascript") or "/usr/bin/osascript"
    escaped = target.replace('"', '\\"')
    try:
        proc = subprocess.run(
            [osascript, "-e", f'tell application "{escaped}" to activate'],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def query_ax_elements_macos(max_items: int = 35) -> list[dict[str, Any]]:
    """Query visible UI elements in the frontmost macOS window via System Events."""
    if sys.platform != "darwin":
        return []
    osascript = shutil.which("osascript") or "/usr/bin/osascript"
    script = (
        'tell application "System Events"\n'
        "  set frontApp to first application process whose frontmost is true\n"
        "  set appName to name of frontApp\n"
        "  set uiList to {}\n"
        "  try\n"
        "    set elems to entire contents of front window of frontApp\n"
        f"    repeat with i from 1 to (count of elems)\n"
        f"      if i > {max_items} then exit repeat\n"
        "      set e to item i of elems\n"
        "      try\n"
        "        set eName to name of e\n"
        "        set eRole to role of e\n"
        "        set ePos to position of e\n"
        "        set eSize to size of e\n"
        '        set end of uiList to (eName & "|" & eRole & "|" & (item 1 of ePos) & "|" & (item 2 of ePos) & "|" & (item 1 of eSize) & "|" & (item 2 of eSize))\n'
        "      end try\n"
        "    end repeat\n"
        "  end try\n"
        "  return uiList\n"
        "end tell"
    )
    try:
        proc = subprocess.run([osascript, "-e", script], capture_output=True, text=True, timeout=5, check=False)
        items: list[dict[str, Any]] = []
        for entry in proc.stdout.strip().split(", "):
            parts = entry.split("|")
            if len(parts) == 6 and parts[0]:
                items.append(
                    {
                        "name": parts[0],
                        "role": parts[1],
                        "x": int(parts[2]),
                        "y": int(parts[3]),
                        "w": int(parts[4]),
                        "h": int(parts[5]),
                    }
                )
        return items
    except Exception as exc:
        logger.debug("macOS AX query skipped: %s", exc)
        return []
