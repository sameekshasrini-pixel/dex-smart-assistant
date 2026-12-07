"""Factory for selecting the appropriate cross-platform OS adapter."""

from __future__ import annotations

import sys

from dex.platforms.base import PlatformAdapter
from dex.platforms.macos.adapter import MacOSPlatformAdapter
from dex.platforms.windows.adapter import WindowsPlatformAdapter


def get_platform_adapter(platform_override: str | None = None) -> PlatformAdapter:
    """Return the active PlatformAdapter for Windows or macOS."""
    target = (platform_override or sys.platform).lower()
    if target.startswith("win"):
        return WindowsPlatformAdapter()
    if target == "darwin" or target == "macos":
        return MacOSPlatformAdapter()
    # Fallback to Windows-style paths on POSIX/CI when testing non-macOS environments
    return WindowsPlatformAdapter()
