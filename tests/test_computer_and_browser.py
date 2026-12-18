"""Tests for Phase 4 Computer-Use Engine and Browser Controller across Windows & macOS."""

from __future__ import annotations

from pathlib import Path

import pytest

from dex.app.lifecycle import DexLifecycle
from dex.computer.accessibility import UIElement


def test_accessibility_first_target_ambiguity_and_staleness(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.accessibility.set_mock_elements(
            [
                UIElement(name="Search Bar", role="Edit", x=100, y=50, width=200, height=30),
                UIElement(name="Submit Button", role="Button", x=320, y=50, width=80, height=30),
            ]
        )
        res = lc.targets.find_target("Search Bar")
        assert res.found is True
        assert res.ambiguous is False
        assert res.candidates[0].center_x == 200

        # Multiple matching targets trigger ambiguity
        lc.accessibility.set_mock_elements(
            [
                UIElement(name="Save Draft", role="Button", x=10, y=10, width=40, height=20),
                UIElement(name="Save Final", role="Button", x=60, y=10, width=40, height=20),
            ]
        )
        amb = lc.targets.find_target("Save")
        assert amb.ambiguous is True

        # Stale layout signature blocks click
        lc.permissions.set_state("keyboard_mouse", "granted")
        with pytest.raises(RuntimeError, match="stale"):
            lc.mouse.click(200, 65, expected_layout_signature="outdated_signature")

        # Screen capture permission denial blocks capture
        lc.permissions.set_state("screen_capture", "denied")
        with pytest.raises(PermissionError):
            lc.capture.capture()
    finally:
        lc.shutdown()


def test_cross_platform_shortcuts_and_browser_controls(tmp_path: Path) -> None:
    win_lc = DexLifecycle(data_dir=tmp_path / "win", platform_override="win32", use_keyring=False, simulate_os_actions=True)
    mac_lc = DexLifecycle(data_dir=tmp_path / "mac", platform_override="darwin", use_keyring=False, simulate_os_actions=True)
    win_lc.startup()
    mac_lc.startup()
    try:
        assert win_lc.keyboard.save() == ["ctrl", "s"]
        assert mac_lc.keyboard.save() == ["command", "s"]
        assert win_lc.keyboard.new_tab() == ["ctrl", "t"]
        assert mac_lc.keyboard.new_tab() == ["command", "t"]
        assert win_lc.keyboard.redo() == ["ctrl", "y"]
        assert mac_lc.keyboard.redo() == ["command", "shift", "z"]

        ok, msg = win_lc.browser.search_youtube("SketchUp tutorials")
        assert ok is True
        assert "YouTube" in msg
        assert "youtube.com/results?search_query=SketchUp+tutorials" in win_lc.browser.current_url

        assert "new browser tab" in win_lc.browser.new_tab().lower()
        assert "closed" in win_lc.browser.close_tab().lower()
        assert "reopened" in win_lc.browser.reopen_tab().lower()
        assert "switched" in win_lc.browser.switch_tab().lower()

        from dex.browser.website_search import extract_first_youtube_video_id

        assert extract_first_youtube_video_id('{"videoId":"dQw4w9WgXcQ"}') == "dQw4w9WgXcQ"
    finally:
        win_lc.shutdown()
        mac_lc.shutdown()


def test_layout_signature_matches_under_dpi_scaling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from PIL import Image, ImageGrab

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.permissions.set_state("screen_capture", "granted")
        lc.permissions.set_state("keyboard_mouse", "granted")

        # Simulate 150% DPI scaling: physical 1920x1080 vs Qt logical 1280x720 * 1.5
        monkeypatch.setattr(ImageGrab, "grab", lambda all_screens=False: Image.new("RGB", (1920, 1080)))

        class _FakeGeo:
            def width(self) -> int:
                return 1280

            def height(self) -> int:
                return 720

        class _FakeScreen:
            def geometry(self) -> _FakeGeo:
                return _FakeGeo()

            def devicePixelRatio(self) -> float:
                return 1.5

        class _FakeQGuiApplication:
            @staticmethod
            def platformName() -> str:
                return "windows"

            @staticmethod
            def primaryScreen() -> _FakeScreen:
                return _FakeScreen()

        fake_pyside = types.ModuleType("PySide6")
        fake_qtgui = types.ModuleType("PySide6.QtGui")
        fake_qtgui.QGuiApplication = _FakeQGuiApplication  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "PySide6", fake_pyside)
        monkeypatch.setitem(sys.modules, "PySide6.QtGui", fake_qtgui)

        snap = lc.capture.capture()
        assert snap.layout_signature == lc.capture.current_layout_signature()
        lc.mouse.click(100, 100, expected_layout_signature=snap.layout_signature)
    finally:
        lc.shutdown()


def test_gesture_controller_actions_cooldown_and_permissions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import dex.computer.gestures as gestures_mod

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.permissions.set_state("keyboard_mouse", "granted")
        vol_calls: list[str] = []
        monkeypatch.setattr(
            gestures_mod,
            "adjust_system_volume",
            lambda _os, action, **_kw: (vol_calls.append(action), f"vol:{action}")[1],
        )

        # Start / Stop lifecycle
        ok_start, _ = lc.set_gestures_enabled(True)
        assert ok_start is True
        assert lc.gestures_enabled is True
        assert lc.get_status().gestures_enabled is True

        # UP -> scroll up, cooldown blocks immediate repeat, DOWN -> scroll down, RIGHT/LEFT -> volume
        lc.gestures.cooldown_sec = 0.0
        assert lc.gestures.handle_gesture("UP") is True
        assert lc.gestures.handle_gesture("DOWN") is True
        assert lc.gestures.handle_gesture("RIGHT") is True
        assert lc.gestures.handle_gesture("LEFT") is True
        assert lc.gestures.handle_gesture("UNKNOWN") is False

        scrolls = [a["clicks"] for a in lc.mouse.action_log if a.get("action") == "scroll"]
        assert scrolls == [5, -5]
        assert vol_calls == ["up", "down"]

        # Cooldown blocks rapid double triggers
        lc.gestures.cooldown_sec = 10.0
        assert lc.gestures.handle_gesture("UP") is False

        # Emergency stop halts gestures
        lc.trigger_emergency_stop()
        assert lc.gestures_enabled is False
        assert lc.gestures.status == "Off"

        # Permission denial blocks start & handling
        lc.permissions.set_state("keyboard_mouse", "denied")
        ok_denied, _ = lc.set_gestures_enabled(True)
        assert ok_denied is False
        assert lc.gestures.handle_gesture("UP") is False
    finally:
        lc.shutdown()
