"""Abstract platform adapter interface for Windows and macOS parity."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class InstalledApp:
    """Discovered desktop application entry."""

    name: str
    executable: str
    source: str


@dataclass(frozen=True, slots=True)
class OSPermissionStatus:
    """Operating-system-level permission readiness report."""

    microphone: str  # "granted" | "denied" | "unknown"
    screen_capture: str
    accessibility: str
    notes: str = ""


class PlatformAdapter(ABC):
    """Defines OS-specific operations isolated behind one cross-platform interface."""

    @property
    @abstractmethod
    def os_name(self) -> str:
        """Canonical platform name ('windows', 'macos', or 'linux')."""

    @property
    @abstractmethod
    def primary_modifier(self) -> str:
        """Primary shortcut modifier ('ctrl' on Windows, 'command' on macOS)."""

    @abstractmethod
    def get_data_dir(self) -> Path:
        """Return the OS-appropriate user data directory for DEX."""

    @abstractmethod
    def get_config_dir(self) -> Path:
        """Return the OS-appropriate user config directory for DEX."""

    @abstractmethod
    def get_log_dir(self) -> Path:
        """Return the OS-appropriate log directory for DEX."""

    @abstractmethod
    def discover_installed_apps(self) -> list[InstalledApp]:
        """Discover installed desktop applications without hardcoded-only paths."""

    @abstractmethod
    def launch_app(self, app_name_or_path: str) -> bool:
        """Launch a known or discovered application safely."""

    @abstractmethod
    def check_os_permissions(self) -> OSPermissionStatus:
        """Probe OS-level microphone, screen capture, and accessibility permissions."""

    @abstractmethod
    def audio_aec_backend(self) -> str:
        """Return the preferred echo-cancellation backend identifier for this OS."""

    def format_shortcut(self, key: str) -> str:
        """Format a primary-modifier shortcut for display (e.g., Ctrl+S / Cmd+S)."""
        prefix = "Cmd" if self.primary_modifier == "command" else "Ctrl"
        return f"{prefix}+{key.upper()}"
