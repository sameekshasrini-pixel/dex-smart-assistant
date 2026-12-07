"""Headless PySide6 UI acceptance tests for Phase 1 Dashboard, Settings, and Overlay."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PySide6 = pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dex.app.lifecycle import DexLifecycle  # noqa: E402
from dex.ui.dashboard import MainDashboard  # noqa: E402
from dex.ui.floating_overlay import FloatingOverlay, OverlayState  # noqa: E402
from dex.ui.settings import SETTINGS_CATEGORIES  # noqa: E402


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_dashboard_and_ten_settings_pages(qapp: QApplication, tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="darwin", use_keyring=False)
    lc.startup()
    win = MainDashboard(lc)
    try:
        assert win._settings_view._stack.count() == len(SETTINGS_CATEGORIES) == 10

        # Submit a text command through UI handler
        win._cmd_input.setText("What's today's date?")
        win._send_text_command()
        assert "Today is" in win._conv_log.toPlainText()
        assert win._task_table.rowCount() >= 1

        # Toggle dry-run quick action
        win._toggle_dry_run()
        assert lc.config.general.dry_run_mode is True

        # Switch through pages
        win._switch_page(1)
        assert win._pages.currentIndex() == 1
        win._switch_page(2)
        assert win._pages.currentIndex() == 2
        assert win._permissions_view._perm_table.rowCount() >= 9
    finally:
        win.close()


def test_floating_overlay_nine_states_and_flags(qapp: QApplication) -> None:
    overlay = FloatingOverlay(timeout_sec=5.0, compact_default=True)
    try:
        flags = overlay.windowFlags()
        assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
        assert bool(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        assert bool(flags & Qt.WindowType.FramelessWindowHint)

        assert overlay.is_compact is True
        overlay.toggle_compact()
        assert overlay.is_compact is False

        for state in OverlayState:
            overlay.set_state(state, f"Testing {state.value}")
            assert overlay.current_state == state
    finally:
        overlay.close()
