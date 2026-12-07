"""Cross-platform OS adapter package."""

from dex.platforms.base import InstalledApp, OSPermissionStatus, PlatformAdapter
from dex.platforms.factory import get_platform_adapter

__all__ = [
    "InstalledApp",
    "OSPermissionStatus",
    "PlatformAdapter",
    "get_platform_adapter",
]
