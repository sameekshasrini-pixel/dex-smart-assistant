"""Windows 10/11 platform adapter."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from dex.platforms.base import InstalledApp, OSPermissionStatus, PlatformAdapter

logger = logging.getLogger("dex.platforms.windows")


class WindowsPlatformAdapter(PlatformAdapter):
    """Windows 10/11 implementation of PlatformAdapter."""

    @property
    def os_name(self) -> str:
        return "windows"

    @property
    def primary_modifier(self) -> str:
        return "ctrl"

    def get_data_dir(self) -> Path:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "DEX"

    def get_config_dir(self) -> Path:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "DEX"

    def get_log_dir(self) -> Path:
        return self.get_data_dir() / "logs"

    def discover_installed_apps(self) -> list[InstalledApp]:
        discovered: dict[str, InstalledApp] = {}

        # 1. Windows Registry App Paths (available only on win32)
        if sys.platform == "win32":
            try:
                import winreg

                reg_paths = (
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
                    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
                )
                for hive, subkey_path in reg_paths:
                    try:
                        with winreg.OpenKey(hive, subkey_path) as key:
                            index = 0
                            while True:
                                try:
                                    subkey_name = winreg.EnumKey(key, index)
                                    index += 1
                                    with winreg.OpenKey(key, subkey_name) as app_key:
                                        exe_path, _ = winreg.QueryValueEx(app_key, "")
                                        if exe_path:
                                            clean_exe = str(exe_path).strip().strip('"')
                                            stem = Path(subkey_name).stem.lower()
                                            if stem and Path(clean_exe).exists():
                                                discovered.setdefault(
                                                    stem,
                                                    InstalledApp(
                                                        name=Path(subkey_name).stem,
                                                        executable=clean_exe,
                                                        source="registry",
                                                    ),
                                                )
                                except OSError:
                                    break
                    except OSError:
                        continue
            except Exception as exc:
                logger.debug("Windows registry app scan skipped: %s", exc)

        # 2. Well-known system utilities on PATH
        for name, binary in (
            ("Notepad", "notepad.exe"),
            ("Calculator", "calc.exe"),
            ("Paint", "mspaint.exe"),
            ("File Explorer", "explorer.exe"),
        ):
            resolved = shutil.which(binary)
            if resolved:
                discovered.setdefault(
                    name.lower(),
                    InstalledApp(name=name, executable=resolved, source="system_path"),
                )

        # 3. Common user/system install locations for Chrome, Edge, VS Code
        local_app = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)")

        candidate_bins = (
            ("Google Chrome", prog_files / "Google" / "Chrome" / "Application" / "chrome.exe"),
            ("Google Chrome", prog_files_x86 / "Google" / "Chrome" / "Application" / "chrome.exe"),
            ("Microsoft Edge", prog_files_x86 / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            ("Microsoft Edge", prog_files / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            ("Visual Studio Code", local_app / "Programs" / "Microsoft VS Code" / "Code.exe"),
            ("Visual Studio Code", prog_files / "Microsoft VS Code" / "Code.exe"),
        )
        for label, path in candidate_bins:
            if path.exists():
                discovered.setdefault(
                    label.lower(),
                    InstalledApp(name=label, executable=str(path), source="standard_dir"),
                )

        return sorted(discovered.values(), key=lambda item: item.name.lower())

    def launch_app(self, app_name_or_path: str) -> bool:
        target = app_name_or_path.strip()
        if not target:
            return False

        executable = None
        if Path(target).exists():
            executable = target
        else:
            needle = target.lower()
            for app in self.discover_installed_apps():
                if app.name.lower() == needle or needle in app.name.lower():
                    executable = app.executable
                    break
            if executable is None:
                executable = shutil.which(target)

        if not executable:
            logger.warning("Application not found on Windows: %s", target)
            return False

        try:
            subprocess.Popen([executable], shell=False)
            return True
        except Exception as exc:
            logger.error("Failed to launch '%s': %s", executable, exc)
            return False

    def check_os_permissions(self) -> OSPermissionStatus:
        mic_state = "unknown"
        if sys.platform == "win32":
            try:
                import winreg

                cap_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cap_path) as key:
                    value, _ = winreg.QueryValueEx(key, "Value")
                    mic_state = "granted" if str(value).lower() == "allow" else "denied"
            except OSError:
                mic_state = "unknown"

        return OSPermissionStatus(
            microphone=mic_state,
            screen_capture="granted",
            accessibility="granted",
            notes="Windows desktop apps generally permit UIA and screen capture without separate prompts.",
        )

    def audio_aec_backend(self) -> str:
        return "windows_wasapi_apo_or_speex"
