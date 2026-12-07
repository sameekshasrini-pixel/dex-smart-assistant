"""Tests for DexLifecycle startup, commands, mic permissions, and emergency stop."""

from __future__ import annotations

from pathlib import Path

from dex.app.lifecycle import DexLifecycle


def test_lifecycle_flow(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False)
    lc.startup()
    try:
        ok, _ = lc.set_microphone_enabled(True)
        assert ok is True
        assert lc.microphone_enabled is True

        reply, task = lc.submit_text_command("What time is it?")
        assert "Current local time" in reply
        assert task.status == "Completed"

        lc.trigger_emergency_stop()
        assert lc.emergency_stopped is True
        assert lc.microphone_enabled is False

        lc.clear_emergency_stop()
        lc.permissions.set_state("microphone", "denied")
        ok2, msg2 = lc.set_microphone_enabled(True)
        assert ok2 is False
        assert "denied" in msg2.lower()
    finally:
        lc.shutdown()
