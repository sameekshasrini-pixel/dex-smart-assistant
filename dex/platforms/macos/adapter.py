"""macOS platform adapter."""

from __future__ import annotations

import logging
import plistlib
import shutil
import subprocess
from pathlib import Path

from dex.platforms.base import InstalledApp, OSPermissionStatus, PlatformAdapter

logger = logging.getLogger("dex.platforms.macos")


class MacOSPlatformAdapter(PlatformAdapter):
    """macOS implementation of PlatformAdapter with Cmd modifiers and Apple-specific isolation."""

    @property
    def os_name(self) -> str:
        return "macos"

    @property
    def primary_modifier(self) -> str:
        return "command"

    def get_data_dir(self) -> Path:
        return Path.home() / "Library" / "Application Support" / "DEX"

    def get_config_dir(self) -> Path:
        return Path.home() / "Library" / "Application Support" / "DEX"

    def get_log_dir(self) -> Path:
        return Path.home() / "Library" / "Logs" / "DEX"

    def discover_installed_apps(self) -> list[InstalledApp]:
        discovered: dict[str, InstalledApp] = {}
        app_dirs = (
            Path("/Applications"),
            Path("/System/Applications"),
            Path.home() / "Applications",
        )
        for directory in app_dirs:
            if not directory.exists():
                continue
            for bundle in directory.glob("*.app"):
                display_name = bundle.stem
                plist_path = bundle / "Contents" / "Info.plist"
                if plist_path.exists():
                    try:
                        with plist_path.open("rb") as fh:
                            info = plistlib.load(fh)
                        display_name = str(
                            info.get("CFBundleDisplayName")
                            or info.get("CFBundleName")
                            or bundle.stem
                        )
                    except Exception:
                        pass
                discovered.setdefault(
                    display_name.lower(),
                    InstalledApp(
                        name=display_name,
                        executable=str(bundle),
                        source="app_bundle",
                    ),
                )
        return sorted(discovered.values(), key=lambda item: item.name.lower())

    def launch_app(self, app_name_or_path: str) -> bool:
        target = app_name_or_path.strip()
        if not target:
            return False

        open_bin = shutil.which("open") or "/usr/bin/open"
        bundle_path: str | None = None
        if Path(target).exists():
            bundle_path = target
        else:
            needle = target.lower()
            for app in self.discover_installed_apps():
                if app.name.lower() == needle or needle in app.name.lower():
                    bundle_path = app.executable
                    break

        try:
            if bundle_path:
                subprocess.Popen([open_bin, bundle_path], shell=False)
            else:
                subprocess.Popen([open_bin, "-a", target], shell=False)
            return True
        except Exception as exc:
            logger.error("Failed to launch '%s' on macOS: %s", target, exc)
            return False

    def check_os_permissions(self) -> OSPermissionStatus:
        return OSPermissionStatus(
            microphone="unknown",
            screen_capture="unknown",
            accessibility="unknown",
            notes=(
                "On macOS, grant Microphone, Screen Recording, and Accessibility under "
                "System Settings -> Privacy & Security."
            ),
        )

    def audio_aec_backend(self) -> str:
        return "macos_coreaudio_voiceprocessing"
