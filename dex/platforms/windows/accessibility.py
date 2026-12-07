"""Windows UI Automation (UIA) and active window inspection helpers."""

from __future__ import annotations

import ctypes
import json
import logging
import subprocess
import sys
from typing import Any

logger = logging.getLogger("dex.platforms.windows.accessibility")


def get_active_window_title_windows() -> str:
    """Return the foreground window title on Windows using user32."""
    if sys.platform != "win32":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def focus_window_windows(app_name: str) -> bool:
    """Find a visible top-level window matching `app_name` and bring it to foreground."""
    if sys.platform != "win32":
        return False
    needle = app_name.strip().lower()
    if not needle:
        return False

    aliases: dict[str, tuple[str, ...]] = {
        "notepad": ("notepad", "notes.txt"),
        "chrome": ("chrome", "google chrome"),
        "microsoft edge": ("edge", "microsoft edge"),
        "visual studio code": ("visual studio code", "vs code", "code"),
        "calculator": ("calculator",),
        "paint": ("paint",),
        "file explorer": ("file explorer", "explorer"),
        "instamart": ("instamart", "swiggy"),
        "swiggy": ("swiggy", "instamart"),
        "amazon": ("amazon",),
    }
    search_terms = aliases.get(needle, (needle,))

    try:
        import ctypes.wintypes

        user32 = ctypes.windll.user32
        matched_hwnd: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip().lower()
            # Never match DEX's own dashboard window
            if "dex — personal ai desktop assistant" in title:
                return True
            if any(term in title for term in search_terms):
                matched_hwnd.append(hwnd)
                return False
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        if not matched_hwnd:
            return False

        hwnd = matched_hwnd[0]
        SW_RESTORE = 9
        HWND_TOPMOST = -1
        HWND_NOTOPMOST = -2
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)

        kernel32 = ctypes.windll.kernel32
        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if attached_target and target_tid:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg and fg_tid:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception as exc:
        logger.debug("focus_window_windows failed for '%s': %s", app_name, exc)
        return False


def query_uia_elements_windows(max_items: int = 120) -> list[dict[str, Any]]:
    """Inspect interactive UIA controls in the foreground window via DPI-aware PowerShell UIA."""
    if sys.platform != "win32":
        return []
    ps_script = (
        "Add-Type 'using System.Runtime.InteropServices; "
        "public class DexDpi { [DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware(); }'; "
        "[void][DexDpi]::SetProcessDPIAware(); "
        "Add-Type -AssemblyName UIAutomationClient; "
        "Add-Type -AssemblyName UIAutomationTypes; "
        "$win = [System.Windows.Automation.AutomationElement]::FocusedElement; "
        "if ($win -eq $null) { Write-Output '[]'; exit }; "
        "$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker; "
        "$root = $win; "
        "while ($root -ne $null -and $root.Current.ControlType.ProgrammaticName -ne 'ControlType.Window') { "
        "  $p = $walker.GetParent($root); if ($p -eq $null -or $p.Current.Name -eq 'Desktop 1') { break }; $root = $p "
        "}; "
        "$cond = [System.Windows.Automation.Condition]::TrueCondition; "
        "$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond); "
        "$out = @(); "
        "for ($i = 0; $i -lt [Math]::Min($all.Count, 400); $i++) { "
        "  $el = $all.Item($i); $c = $el.Current; "
        "  if ($c.Name -and -not $c.IsOffscreen) { "
        "    $r = $c.BoundingRectangle; "
        "    if ($r.Width -gt 0 -and $r.Height -gt 0) { "
        "      $out += @{ name=$c.Name; role=$c.ControlType.ProgrammaticName; "
        "        x=[int]$r.X; y=[int]$r.Y; w=[int]$r.Width; h=[int]$r.Height }; "
        f"      if ($out.Count -ge {max_items}) {{ break }} "
        "    } "
        "  } "
        "}; "
        "$out | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        raw = proc.stdout.strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return [parsed]
        return parsed if isinstance(parsed, list) else []
    except Exception as exc:
        logger.debug("Windows UIA query skipped: %s", exc)
        return []
