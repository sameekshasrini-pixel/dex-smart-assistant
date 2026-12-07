"""Tests for Windows and macOS cross-platform adapter parity."""

from __future__ import annotations

from dex.platforms.factory import get_platform_adapter


def test_windows_and_macos_adapter_parity() -> None:
    win = get_platform_adapter("win32")
    mac = get_platform_adapter("darwin")

    assert win.os_name == "windows"
    assert win.primary_modifier == "ctrl"
    assert win.format_shortcut("s") == "Ctrl+S"
    assert "DEX" in str(win.get_data_dir())

    assert mac.os_name == "macos"
    assert mac.primary_modifier == "command"
    assert mac.format_shortcut("s") == "Cmd+S"
    assert "Application Support" in str(mac.get_data_dir())

    # Both adapters must safely return permission reports and AEC backends without crashing
    assert win.audio_aec_backend() != mac.audio_aec_backend()
    assert win.check_os_permissions().screen_capture in ("granted", "denied", "unknown")
    assert mac.check_os_permissions().accessibility in ("granted", "denied", "unknown")
