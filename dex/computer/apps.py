"""Application discovery, launching, readiness check, and focus tracking."""

from __future__ import annotations

import logging
import time

from dex.app.configuration import DexConfig
from dex.computer.screen_capture import get_active_window_title
from dex.platforms.base import InstalledApp, PlatformAdapter

logger = logging.getLogger("dex.computer.apps")


class AppManager:
    """Discovers and launches desktop apps and tracks active application focus with timeout."""

    def __init__(self, config: DexConfig, platform: PlatformAdapter, simulate: bool = False) -> None:
        self._config = config
        self._platform = platform
        self.simulate = simulate
        self._focused_app: str = ""
        self._focused_at: float = 0.0
        self.launched_history: list[str] = []

    def get_focused_app(self) -> str:
        """Return currently remembered app focus if within configurable timeout."""
        if not self._focused_app:
            return ""
        timeout = max(5.0, float(self._config.computer.app_focus_timeout_sec))
        if (time.monotonic() - self._focused_at) > timeout:
            self._focused_app = ""
            return ""
        return self._focused_app

    def set_focused_app(self, app_name: str) -> None:
        self._focused_app = app_name.strip().lower()
        self._focused_at = time.monotonic()

    def discover_apps(self) -> list[InstalledApp]:
        apps: list[InstalledApp] = []
        if self._config.applications.auto_discover_apps:
            apps.extend(self._platform.discover_installed_apps())
        for name, path in self._config.applications.custom_app_paths.items():
            apps.append(InstalledApp(name=name, executable=path, source="custom_config"))
        return apps

    def launch(self, app_name: str) -> tuple[bool, str]:
        target = app_name.strip()
        if not target:
            return False, "No application name provided."

        custom_paths = {k.lower(): v for k, v in self._config.applications.custom_app_paths.items()}
        resolved_target = custom_paths.get(target.lower(), target)

        self.launched_history.append(target)
        if self.simulate:
            self.set_focused_app(target)
            return True, f"Opened {target}."

        ok = self._platform.launch_app(resolved_target)
        if ok:
            self.set_focused_app(target)
            return True, f"Opened {target}."
        return False, f"Application '{target}' is not installed or could not be launched."

    def wait_until_ready(self, app_name: str, timeout_sec: float = 4.0) -> bool:
        """Wait briefly until the target app window becomes visible or ready."""
        if self.simulate:
            self.set_focused_app(app_name)
            return True
        deadline = time.monotonic() + min(max(timeout_sec, 0.5), 5.0)
        needle = app_name.strip().lower()
        while time.monotonic() < deadline:
            if self.focus_app(app_name):
                self.set_focused_app(app_name)
                return True
            title = get_active_window_title(self._platform.os_name).lower()
            if needle and needle in title:
                self.set_focused_app(app_name)
                return True
            time.sleep(0.25)
        return False

    def focus_app(self, app_name: str) -> bool:
        """Bring the target application window back to foreground focus before typing/shortcuts."""
        if not app_name.strip():
            return False
        self.set_focused_app(app_name)
        if self.simulate:
            return True
        if self._platform.os_name == "windows":
            from dex.platforms.windows.accessibility import focus_window_windows

            return focus_window_windows(app_name)
        if self._platform.os_name == "macos":
            from dex.platforms.macos.accessibility import focus_window_macos

            return focus_window_macos(app_name)
        return False
