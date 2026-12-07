"""UI integration tests for confirmation overlay/banner and productivity view."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from dex.app.lifecycle import DexLifecycle  # noqa: E402
from dex.automation.models import TaskStatus  # noqa: E402
from dex.ui.dashboard import MainDashboard  # noqa: E402
from dex.ui.floating_overlay import FloatingOverlay, OverlayState  # noqa: E402


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_dashboard_confirmation_banner_and_productivity_tab(qapp: QApplication, tmp_path: Path) -> None:
    lc = DexLifecycle(
        data_dir=tmp_path,
        platform_override="win32",
        use_keyring=False,
        simulate_os_actions=True,
    )
    lc.startup()
    win = MainDashboard(lc)
    win.show_on_startup()
    try:
        assert win.isVisible() is True
        assert win._overlay.isVisible() is True
        assert win.width() >= 640
        assert win._overlay.width() >= 300

        # Trigger a compound command requiring confirmation
        win._cmd_input.setText("Open Notepad, type Hello DEX")
        win._send_text_command()
        assert win._confirm_banner.isHidden() is False
        assert win._confirm_banner.isVisible() is True
        assert win._overlay.current_state == OverlayState.CONFIRMATION_REQUIRED

        # Approve via overlay signal
        win._overlay.confirmed.emit(True)
        assert win._confirm_banner.isHidden() is True
        assert lc.last_plan is not None
        assert lc.last_plan.status == TaskStatus.COMPLETED

        # Switch to Productivity page (index 3) and add a note
        win._switch_page(3)
        assert win._pages.currentIndex() == 3
        win._productivity_view._note_title.setText("UI Note")
        win._productivity_view._note_body.setText("Saved from ProductivityView")
        win._productivity_view._add_note()
        assert win._productivity_view._notes_table.rowCount() == 1
    finally:
        win.close()


def test_gui_entrypoint_shows_dashboard_and_overlay(qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtCore import QTimer
    from dex.app import main as app_main

    monkeypatch.setenv("DEX_DATA_DIR", str(tmp_path))
    observed: dict[str, bool] = {"dashboard": False, "overlay": False}

    def _verify_and_quit() -> None:
        for w in qapp.topLevelWidgets():
            if isinstance(w, MainDashboard) and w.isVisible():
                observed["dashboard"] = True
            if isinstance(w, FloatingOverlay) and w.isVisible():
                observed["overlay"] = True
        qapp.quit()

    quit_timer = QTimer()
    quit_timer.setInterval(120)
    quit_timer.timeout.connect(_verify_and_quit)
    quit_timer.start()
    try:
        rc = app_main.main([])
    finally:
        quit_timer.stop()
    assert rc == 0
    assert observed["dashboard"] is True
    assert observed["overlay"] is True
