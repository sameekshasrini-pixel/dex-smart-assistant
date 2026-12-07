"""Cross-platform accessibility / UI automation facade (Windows UIA & macOS AX)."""

from __future__ import annotations

from dataclasses import dataclass

from dex.platforms.base import PlatformAdapter
from dex.security.permissions import PermissionManager


@dataclass(frozen=True, slots=True)
class UIElement:
    """Normalized interactive UI element returned by OS accessibility or vision detection."""

    name: str
    role: str
    x: int
    y: int
    width: int
    height: int
    source: str = "accessibility"  # accessibility | vision
    confidence: float = 0.95

    @property
    def center_x(self) -> int:
        return self.x + max(0, self.width // 2)

    @property
    def center_y(self) -> int:
        return self.y + max(0, self.height // 2)


class AccessibilityInspector:
    """Queries interactive UI controls via Windows UIA or macOS Accessibility."""

    def __init__(self, platform: PlatformAdapter, permissions: PermissionManager) -> None:
        self._platform = platform
        self._permissions = permissions
        self._injected_elements: list[UIElement] | None = None

    def set_mock_elements(self, elements: list[UIElement] | None) -> None:
        """Optional deterministic element injection for cross-platform tests."""
        self._injected_elements = elements

    def list_elements(self, max_items: int = 40) -> list[UIElement]:
        if self._permissions.get_state("accessibility") == "denied":
            raise PermissionError("Accessibility permission is denied in Permissions Centre.")

        if self._injected_elements is not None:
            return list(self._injected_elements[:max_items])

        raw: list[dict[str, object]] = []
        if self._platform.os_name == "windows":
            from dex.platforms.windows.accessibility import query_uia_elements_windows

            raw = query_uia_elements_windows(max_items=max_items)
        elif self._platform.os_name == "macos":
            from dex.platforms.macos.accessibility import query_ax_elements_macos

            raw = query_ax_elements_macos(max_items=max_items)

        elements: list[UIElement] = []
        for item in raw:
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            elements.append(
                UIElement(
                    name=name,
                    role=str(item.get("role", "control")),
                    x=int(item.get("x", 0)),
                    y=int(item.get("y", 0)),
                    width=int(item.get("w", 0)),
                    height=int(item.get("h", 0)),
                    source="accessibility",
                    confidence=0.96,
                )
            )
        return elements

    def find_matching_elements(self, query: str) -> list[UIElement]:
        needle = query.strip().lower()
        if not needle:
            return []
        matches: list[UIElement] = []
        for elem in self.list_elements():
            if needle in elem.name.lower() or needle in elem.role.lower():
                matches.append(elem)
        return matches
