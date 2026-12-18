"""Main DEX desktop dashboard window."""

from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QKeySequence, QLinearGradient, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from dex import __version__
from dex.app.lifecycle import DexLifecycle
from dex.automation.models import TaskStatus
from dex.ui.floating_overlay import FloatingOverlay, OverlayState
from dex.ui.permissions_view import PermissionsView
from dex.ui.productivity_view import ProductivityView
from dex.ui.settings import SettingsView
from dex.ui.theme import DARK_GLASS_QSS


class _VoiceBridge(QObject):
    """Thread-safe signal bridge from background VoicePipeline to Qt UI thread."""

    state_changed = Signal(str, str, str)
    audio_level = Signal(float)
    error_occurred = Signal(str)
    command_finished = Signal(str, str, str)


class _GestureBridge(QObject):
    """Thread-safe signal bridge from background GestureController to Qt UI thread."""

    status_changed = Signal(str, str)
    gesture_triggered = Signal(str)


class DexLogoBadge(QWidget):
    """Minimal luminous geometric emblem for DEX identity."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(36, 36)

    @staticmethod
    def create_app_icon(size: int = 64) -> QIcon:
        """Render a crisp luminous DEX icon for taskbar and system tray."""
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor("#38BDF8"))
        grad.setColorAt(1.0, QColor("#6366F1"))
        painter.setBrush(QBrush(grad))
        painter.setPen(Qt.PenStyle.NoPen)
        margin = max(2, size // 16)
        painter.drawRoundedRect(margin, margin, size - 2 * margin, size - 2 * margin, size // 4, size // 4)

        pen = QPen(QColor("#FFFFFF"))
        pen.setWidth(max(2, size // 16))
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        inset = size // 3
        painter.drawEllipse(inset, inset, size - 2 * inset, size - 2 * inset)
        painter.end()
        return QIcon(pm)

    def paintEvent(self, event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0.0, QColor("#38BDF8"))
        grad.setColorAt(1.0, QColor("#6366F1"))
        painter.setBrush(QBrush(grad))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(2, 2, 32, 32, 10, 10)

        pen = QPen(QColor("#FFFFFF"))
        pen.setWidth(2)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(11, 11, 14, 14)
        painter.drawLine(18, 6, 18, 11)
        painter.drawLine(18, 25, 18, 30)


class MainDashboard(QMainWindow):
    """Primary DEX desktop window integrating voice, automation, productivity, settings, and permissions."""

    def __init__(self, lifecycle: DexLifecycle) -> None:
        super().__init__()
        self._lifecycle = lifecycle
        self._overlay_preview_idx = 0
        self._ptt_auto_armed = False
        self._overlay = FloatingOverlay(
            timeout_sec=lifecycle.config.general.overlay_timeout_sec,
            compact_default=lifecycle.config.advanced.overlay_compact_default,
        )
        self._overlay.cancelled.connect(self._on_overlay_cancelled)
        self._overlay.confirmed.connect(self._on_confirmation_decision)

        self._voice_bridge = _VoiceBridge(self)
        self._voice_bridge.state_changed.connect(self._on_voice_state)
        self._voice_bridge.audio_level.connect(self._overlay.set_audio_level)
        self._voice_bridge.error_occurred.connect(self._on_voice_error)
        self._voice_bridge.command_finished.connect(self._on_voice_command_finished)

        # Attach thread-safe UI callbacks to VoicePipeline and lifecycle voice results
        self._lifecycle.voice._on_state = lambda s, t, d: self._voice_bridge.state_changed.emit(s, t, d)
        self._lifecycle.voice._on_audio_level = lambda rms: self._voice_bridge.audio_level.emit(rms)
        self._lifecycle.voice._on_error = lambda err: self._voice_bridge.error_occurred.emit(err)
        self._lifecycle.on_voice_result = lambda instr, rep, st: self._voice_bridge.command_finished.emit(instr, rep, st)

        self._gesture_bridge = _GestureBridge(self)
        self._gesture_bridge.status_changed.connect(self._on_gesture_status)
        self._gesture_bridge.gesture_triggered.connect(self._on_gesture_triggered)
        self._lifecycle.gestures._on_status = lambda st, port: self._gesture_bridge.status_changed.emit(st, port)
        self._lifecycle.gestures._on_gesture = lambda g: self._gesture_bridge.gesture_triggered.emit(g)

        self.setWindowTitle(f"DEX — Personal AI Desktop Assistant (v{__version__})")
        self.setWindowIcon(DexLogoBadge.create_app_icon(64))
        self.resize(1180, 760)
        self.setMinimumSize(940, 620)
        self.setStyleSheet(DARK_GLASS_QSS)

        self._build_ui()
        self._init_tray()
        self.refresh_all()

        self._schedule_timer = QTimer(self)
        self._schedule_timer.setInterval(15000)
        self._schedule_timer.timeout.connect(self._check_due_productivity)
        self._schedule_timer.start()

    def _init_tray(self) -> None:
        """Create a system tray icon so DEX is always reachable even behind fullscreen apps."""
        self._tray: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(DexLogoBadge.create_app_icon(64), self)
        tray.setToolTip("DEX — Personal AI Desktop Assistant")
        menu = QMenu(self)
        show_dash = menu.addAction("Show DEX Dashboard")
        show_dash.triggered.connect(self.bring_to_front)
        show_ov = menu.addAction("Show Floating Overlay")
        show_ov.triggered.connect(self.show_floating_overlay)
        menu.addSeparator()
        stop_act = menu.addAction("Emergency Stop")
        stop_act.triggered.connect(self._on_emergency_stop)
        quit_act = menu.addAction("Quit DEX")
        quit_act.triggered.connect(self.close)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.bring_to_front()
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
            else None
        )
        tray.show()
        self._tray = tray

    def bring_to_front(self) -> None:
        """Restore and force the dashboard window above background/IDE windows."""
        self.show()
        self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        self.raise_()
        self.activateWindow()
        self._force_windows_zorder(topmost_pulse=True)

    def _force_windows_zorder(self, topmost_pulse: bool = False) -> None:
        """Bypass Windows background foreground-lock so newly launched GUI appears visibly on top."""
        import sys

        if sys.platform != "win32":
            return
        try:
            import ctypes
            from PySide6.QtGui import QGuiApplication

            if QGuiApplication.platformName() == "offscreen":
                return
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            HWND_TOPMOST = -1
            HWND_NOTOPMOST = -2
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_SHOWWINDOW = 0x0040
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)
            if topmost_pulse:
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
                user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def show_on_startup(self) -> None:
        """Center and show both the MainDashboard and the non-focus-stealing FloatingOverlay."""
        from PySide6.QtGui import QGuiApplication

        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            w = min(self.width(), max(640, geo.width() - 40))
            h = min(self.height(), max(480, geo.height() - 60))
            self.resize(w, h)
            self.move(
                geo.center().x() - self.width() // 2,
                geo.center().y() - self.height() // 2,
            )

        self.bring_to_front()
        self.show_floating_overlay()

    def show_floating_overlay(self) -> None:
        """Position and show the floating translucent popup without stealing keyboard focus."""
        self._overlay.position_top_center()
        self._overlay.show()
        self._overlay.raise_()
        self._overlay.ensure_topmost_windows()

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("RootSurface")
        self.setCentralWidget(root)

        outer_layout = QHBoxLayout(root)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # Left Navigation Rail
        nav_rail = QFrame()
        nav_rail.setObjectName("NavRail")
        nav_rail.setFixedWidth(220)
        nav_layout = QVBoxLayout(nav_rail)
        nav_layout.setContentsMargins(14, 18, 14, 18)
        nav_layout.setSpacing(10)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = DexLogoBadge()
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        title_lbl = QLabel("DEX")
        title_lbl.setStyleSheet("font-size: 18px; font-weight: 700; color: #F8FAFC; letter-spacing: 1px;")
        sub_lbl = QLabel(f"v{__version__} • {self._lifecycle.platform.os_name.title()}")
        sub_lbl.setObjectName("MutedText")
        brand_text.addWidget(title_lbl)
        brand_text.addWidget(sub_lbl)
        brand_row.addWidget(logo)
        brand_row.addLayout(brand_text, 1)
        nav_layout.addLayout(brand_row)
        nav_layout.addSpacing(12)

        self._nav_buttons: list[QPushButton] = []
        for idx, label in enumerate(("Dashboard", "Settings", "Permissions && Audit", "Productivity")):
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setProperty("active", idx == 0)
            btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
            nav_layout.addWidget(btn)
            self._nav_buttons.append(btn)

        nav_layout.addStretch(1)

        hotkey_lbl = QLabel(
            f"Modifier: {self._lifecycle.platform.primary_modifier.title()} "
            f"({self._lifecycle.platform.format_shortcut('S')})"
        )
        hotkey_lbl.setObjectName("MutedText")
        nav_layout.addWidget(hotkey_lbl)

        self._stop_btn = QPushButton("STOP DEX (Ctrl+Shift+X)")
        self._stop_btn.setObjectName("DangerButton")
        self._stop_btn.setToolTip("Stop any running command immediately (or click × on the popup / say 'Stop DEX')")
        self._stop_btn.clicked.connect(self._on_emergency_stop)
        nav_layout.addWidget(self._stop_btn)
        QShortcut(QKeySequence("Ctrl+Shift+X"), self).activated.connect(self._on_emergency_stop)

        # Right Area: Top Status Bar + Stacked Pages
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("TopStatusBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(18, 10, 18, 10)
        top_layout.setSpacing(10)

        self._pill_online = QLabel("Network: Not Probed")
        self._pill_online.setObjectName("StatusPill")
        self._pill_mic = QLabel("Mic: Muted")
        self._pill_mic.setObjectName("StatusPill")
        self._pill_ai = QLabel("AI: Missing Keys")
        self._pill_ai.setObjectName("StatusPill")
        self._pill_mode = QLabel("Mode: wake_word")
        self._pill_mode.setObjectName("StatusPill")
        self._pill_gesture = QLabel("Gestures: Off")
        self._pill_gesture.setObjectName("StatusPill")

        top_layout.addWidget(self._pill_online)
        top_layout.addWidget(self._pill_mic)
        top_layout.addWidget(self._pill_ai)
        top_layout.addWidget(self._pill_mode)
        top_layout.addWidget(self._pill_gesture)
        top_layout.addStretch(1)

        self._pages = QStackedWidget()
        self._pages.setContentsMargins(18, 18, 18, 18)

        self._dashboard_page = self._build_dashboard_page()
        self._settings_view = SettingsView(self._lifecycle)
        self._settings_view.settings_saved.connect(self._on_settings_saved)
        self._settings_view.open_permissions_requested.connect(lambda: self._switch_page(2))
        self._settings_view.history_cleared.connect(self.refresh_history)

        self._permissions_view = PermissionsView(self._lifecycle)
        self._permissions_view.permissions_changed.connect(self.refresh_status)

        self._productivity_view = ProductivityView(self._lifecycle)

        self._pages.addWidget(self._dashboard_page)
        self._pages.addWidget(self._settings_view)
        self._pages.addWidget(self._permissions_view)
        self._pages.addWidget(self._productivity_view)

        right_col.addWidget(top_bar)
        right_col.addWidget(self._pages, 1)

        outer_layout.addWidget(nav_rail)
        outer_layout.addLayout(right_col, 1)

    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # Quick Actions Card
        quick_card = QFrame()
        quick_card.setObjectName("GlassCard")
        quick_layout = QHBoxLayout(quick_card)
        quick_layout.setContentsMargins(16, 12, 16, 12)
        quick_layout.setSpacing(10)

        self._btn_mic_toggle = QPushButton("Arm Microphone")
        self._btn_mic_toggle.clicked.connect(self._toggle_mic)

        self._btn_ptt = QPushButton("Hold to Talk")
        self._btn_ptt.pressed.connect(self._on_ptt_pressed)
        self._btn_ptt.released.connect(self._on_ptt_released)

        self._btn_dry_run = QPushButton("Dry-Run: Off")
        self._btn_dry_run.clicked.connect(self._toggle_dry_run)

        self._btn_gesture_toggle = QPushButton("Start Gestures")
        self._btn_gesture_toggle.clicked.connect(self._toggle_gestures)

        self._btn_overlay_preview = QPushButton("Preview Floating Popup")
        self._btn_overlay_preview.clicked.connect(self._preview_overlay)

        self._btn_probe_net = QPushButton("Check Online Status")
        self._btn_probe_net.clicked.connect(lambda: self.refresh_status(probe_network=True))

        quick_layout.addWidget(self._btn_mic_toggle)
        quick_layout.addWidget(self._btn_ptt)
        quick_layout.addWidget(self._btn_dry_run)
        quick_layout.addWidget(self._btn_gesture_toggle)
        quick_layout.addWidget(self._btn_overlay_preview)
        quick_layout.addWidget(self._btn_probe_net)
        quick_layout.addStretch(1)
        layout.addWidget(quick_card)

        # Pending Confirmation Banner (hidden unless awaiting user approval)
        self._confirm_banner = QFrame()
        self._confirm_banner.setObjectName("GlassCard")
        confirm_layout = QHBoxLayout(self._confirm_banner)
        confirm_layout.setContentsMargins(16, 10, 16, 10)
        confirm_layout.setSpacing(10)
        self._confirm_prompt_lbl = QLabel("")
        self._confirm_prompt_lbl.setWordWrap(True)
        self._btn_confirm_yes = QPushButton("Approve Action")
        self._btn_confirm_yes.setObjectName("PrimaryButton")
        self._btn_confirm_yes.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_confirm_yes.clicked.connect(lambda: self._on_confirmation_decision(True))
        self._btn_confirm_no = QPushButton("Decline")
        self._btn_confirm_no.setObjectName("DangerButton")
        self._btn_confirm_no.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_confirm_no.clicked.connect(lambda: self._on_confirmation_decision(False))
        confirm_layout.addWidget(self._confirm_prompt_lbl, 1)
        confirm_layout.addWidget(self._btn_confirm_no)
        confirm_layout.addWidget(self._btn_confirm_yes)
        self._confirm_banner.setVisible(False)
        layout.addWidget(self._confirm_banner)

        # Main Split: Conversation Panel + Task History
        split = QHBoxLayout()
        split.setSpacing(14)

        # Conversation Panel
        conv_card = QFrame()
        conv_card.setObjectName("GlassCard")
        conv_layout = QVBoxLayout(conv_card)
        conv_layout.setContentsMargins(16, 14, 16, 14)
        conv_layout.setSpacing(10)

        conv_title = QLabel("Conversation & Text Command Mode")
        conv_title.setObjectName("SectionTitle")
        self._conv_log = QTextEdit()
        self._conv_log.setReadOnly(True)
        self._conv_log.setPlaceholderText("Conversation history will appear here...")

        input_row = QHBoxLayout()
        self._cmd_input = QLineEdit()
        self._cmd_input.setPlaceholderText("Type a command (e.g., 'Open Notepad, type Hello' or 'Stop DEX')...")
        self._cmd_input.returnPressed.connect(self._send_text_command)
        send_btn = QPushButton("Send")
        send_btn.setObjectName("PrimaryButton")
        send_btn.clicked.connect(self._send_text_command)
        input_row.addWidget(self._cmd_input, 1)
        input_row.addWidget(send_btn)

        conv_layout.addWidget(conv_title)
        conv_layout.addWidget(self._conv_log, 1)
        conv_layout.addLayout(input_row)

        # Task History Panel
        task_card = QFrame()
        task_card.setObjectName("GlassCard")
        task_layout = QVBoxLayout(task_card)
        task_layout.setContentsMargins(16, 14, 16, 14)
        task_layout.setSpacing(10)

        task_title = QLabel("Task Execution History")
        task_title.setObjectName("SectionTitle")
        self._task_table = QTableWidget(0, 4)
        self._task_table.setHorizontalHeaderLabels(["ID", "Instruction", "Status", "Dry-Run"])
        self._task_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._task_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._task_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._task_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._task_table.verticalHeader().setVisible(False)
        self._task_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        task_layout.addWidget(task_title)
        task_layout.addWidget(self._task_table, 1)

        split.addWidget(conv_card, 3)
        split.addWidget(task_card, 2)
        layout.addLayout(split, 1)
        return page

    def _switch_page(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        for idx, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", idx == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 2:
            self._permissions_view.refresh()
        elif index == 3:
            self._productivity_view.refresh()

    def _speak_reply_if_enabled(self, reply: str, language: str | None = None) -> None:
        if self._lifecycle.config.voice.spoken_responses and reply.strip():
            lang = language or self._lifecycle.config.general.language
            self._lifecycle.voice.tts.speak(reply, language=lang)

    def _send_text_command(self) -> None:
        text = self._cmd_input.text().strip()
        if not text:
            return
        self._cmd_input.clear()
        self._overlay.set_state(OverlayState.THINKING, text, "Understanding command...")
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            reply, record = self._lifecycle.submit_text_command(text)
            self._apply_task_outcome_to_ui(text, reply, record.status)
            self.refresh_all()
            self._speak_reply_if_enabled(reply)
            return

        def _worker() -> None:
            try:
                reply, record = self._lifecycle.submit_text_command(text)
                self._voice_bridge.command_finished.emit(text, reply, record.status)
                self._speak_reply_if_enabled(reply)
            except Exception as exc:
                self._voice_bridge.command_finished.emit(text, f"Error: {exc}", TaskStatus.FAILED.value)

        threading.Thread(target=_worker, daemon=True, name="dex-ui-cmd").start()

    def _apply_task_outcome_to_ui(self, instruction: str, reply: str, status: str) -> None:
        if status == TaskStatus.WAITING_FOR_CONFIRMATION.value:
            self._confirm_prompt_lbl.setText(reply)
            self._confirm_banner.setVisible(True)
            self._overlay.set_state(OverlayState.CONFIRMATION_REQUIRED, instruction, reply)
            self.show_floating_overlay()
        elif status in (TaskStatus.CANCELLED.value, TaskStatus.FAILED.value):
            self._confirm_banner.setVisible(False)
            self._overlay.set_state(OverlayState.ERROR, instruction, reply, auto_reset=True)
        else:
            self._confirm_banner.setVisible(False)
            self._overlay.set_state(OverlayState.COMPLETED, instruction, reply, auto_reset=True)

    def _on_confirmation_decision(self, approved: bool) -> None:
        self._confirm_banner.setVisible(False)
        self._cmd_input.clearFocus()
        self.clearFocus()
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            res = self._lifecycle.resolve_pending_confirmation(approved)
            if res is not None:
                reply, record = res
                self._apply_task_outcome_to_ui(record.instruction, reply, record.status)
                self.refresh_all()
                self._speak_reply_if_enabled(reply)
            return

        self._overlay.set_state(OverlayState.THINKING, "Confirmed" if approved else "Cancelled", "Executing action...")

        def _worker() -> None:
            try:
                res = self._lifecycle.resolve_pending_confirmation(approved)
                if res is not None:
                    reply, record = res
                    self._voice_bridge.command_finished.emit(record.instruction, reply, record.status)
                    self._speak_reply_if_enabled(reply)
            except Exception as exc:
                self._voice_bridge.command_finished.emit("Confirmation", f"Error: {exc}", TaskStatus.FAILED.value)

        threading.Thread(target=_worker, daemon=True, name="dex-ui-confirm").start()

    def _on_voice_state(self, state_str: str, transcript: str, detail: str) -> None:
        try:
            state = OverlayState(state_str)
        except ValueError:
            state = OverlayState.IDLE
        self._overlay.set_state(state, transcript, detail, auto_reset=(state in (OverlayState.COMPLETED, OverlayState.ERROR)))
        if state != OverlayState.IDLE:
            self.show_floating_overlay()

    def _on_voice_error(self, message: str) -> None:
        self._overlay.set_state(OverlayState.ERROR, "Voice Error", message, auto_reset=True)
        self.show_floating_overlay()

    def _on_voice_command_finished(self, instruction: str, reply: str, status: str) -> None:
        self._apply_task_outcome_to_ui(instruction, reply, status)
        self.refresh_all()

    def _on_ptt_pressed(self) -> None:
        self._ptt_auto_armed = not self._lifecycle.microphone_enabled
        if self._ptt_auto_armed:
            ok, msg = self._lifecycle.set_microphone_enabled(True)
            if not ok:
                self._ptt_auto_armed = False
                self._overlay.set_state(OverlayState.ERROR, "Microphone Blocked", msg, auto_reset=True)
                self.show_floating_overlay()
                return
        self._lifecycle.voice.begin_push_to_talk()
        self.refresh_status()

    def _on_ptt_released(self) -> None:
        self._lifecycle.voice.end_push_to_talk()
        if self._ptt_auto_armed:
            self._ptt_auto_armed = False
            self._lifecycle.set_microphone_enabled(False)
            self.refresh_status()

    def _toggle_mic(self) -> None:
        target = not self._lifecycle.microphone_enabled
        ok, message = self._lifecycle.set_microphone_enabled(target)
        if not ok:
            self._overlay.set_state(OverlayState.ERROR, "Microphone Blocked", message, auto_reset=True)
            self.show_floating_overlay()
        self.refresh_status()

    def _toggle_gestures(self) -> None:
        target = not self._lifecycle.gestures_enabled
        ok, message = self._lifecycle.set_gestures_enabled(target)
        if not ok:
            self._overlay.set_state(OverlayState.ERROR, "Gestures Error", message, auto_reset=True)
            self.show_floating_overlay()
        self.refresh_status()

    def _on_gesture_status(self, status: str, _port: str) -> None:
        self._pill_gesture.setText(f"Gestures: {status}")

    def _on_gesture_triggered(self, gesture: str) -> None:
        self._pill_gesture.setText(f"Gestures: {self._lifecycle.gestures.status} ({gesture})")

    def _toggle_dry_run(self) -> None:
        cfg = self._lifecycle.config
        cfg.general.dry_run_mode = not cfg.general.dry_run_mode
        self._lifecycle.config_manager.save(cfg)
        self._settings_view.load_from_config()
        self.refresh_status()

    def _preview_overlay(self) -> None:
        states = list(OverlayState)
        state = states[self._overlay_preview_idx % len(states)]
        self._overlay_preview_idx += 1
        self._overlay.set_state(
            state,
            "Open Notepad and write Meeting Summary",
            f"Overlay preview ({self._overlay_preview_idx}/{len(states)}): {state.value}",
        )
        self.show_floating_overlay()

    def _on_overlay_cancelled(self) -> None:
        self._confirm_banner.setVisible(False)
        self._lifecycle.trigger_emergency_stop()
        self.refresh_status()

    def _on_emergency_stop(self) -> None:
        self._confirm_banner.setVisible(False)
        self._lifecycle.trigger_emergency_stop()
        self._overlay.set_state(OverlayState.ERROR, "DEX Stopped", "Emergency stop triggered.")
        self.refresh_status()

    def _on_settings_saved(self) -> None:
        self._overlay.set_timeout(self._lifecycle.config.general.overlay_timeout_sec)
        self._lifecycle.voice.refresh_settings()
        self.refresh_status()

    def _check_due_productivity(self) -> None:
        for alarm in self._lifecycle.alarms.due_alarms():
            if alarm.id is not None:
                self._lifecycle.db.set_alarm_enabled(alarm.id, False)
            msg = f"Alarm: {alarm.label}"
            self._overlay.set_state(OverlayState.COMPLETED, msg, "Scheduled alarm triggered", auto_reset=True)
            self.show_floating_overlay()
            self._lifecycle.voice.tts.speak(msg)
        for rem in self._lifecycle.reminders.due_reminders():
            if rem.id is not None:
                self._lifecycle.reminders.complete_reminder(rem.id)
            msg = f"Reminder: {rem.message}"
            self._overlay.set_state(OverlayState.COMPLETED, msg, "Scheduled reminder due", auto_reset=True)
            self.show_floating_overlay()
            self._lifecycle.voice.tts.speak(msg)

    def refresh_all(self) -> None:
        self.refresh_status(probe_network=False)
        self.refresh_history()
        self._productivity_view.refresh()
        self._settings_view.load_from_config()

    def refresh_status(self, probe_network: bool = False) -> None:
        st = self._lifecycle.get_status(probe_network=probe_network)
        self._pill_online.setText("Online" if st.online else ("Offline / Standby" if probe_network else "Status: Ready"))
        if st.emergency_stopped:
            self._pill_mic.setText("Mic: STOPPED")
            self._btn_mic_toggle.setText("Arm Microphone")
        elif st.microphone_enabled:
            self._pill_mic.setText("Mic: Armed")
            self._btn_mic_toggle.setText("Mute Microphone")
        else:
            self._pill_mic.setText("Mic: Muted")
            self._btn_mic_toggle.setText("Arm Microphone")

        providers: list[str] = []
        if st.groq_configured:
            providers.append("Groq")
        if st.gemini_configured:
            providers.append("Gemini")
        self._pill_ai.setText(f"AI: {', '.join(providers) if providers else 'No Keys'}")
        self._pill_mode.setText(f"Mode: {st.listening_mode}")

        dry = self._lifecycle.config.general.dry_run_mode
        self._btn_dry_run.setText(f"Dry-Run: {'On' if dry else 'Off'}")
        self._pill_gesture.setText(f"Gestures: {st.gesture_status}")
        self._btn_gesture_toggle.setText("Stop Gestures" if st.gestures_enabled else "Start Gestures")

    def refresh_history(self) -> None:
        messages = self._lifecycle.db.list_messages(limit=80)
        lines: list[str] = []
        for msg in messages:
            prefix = "You" if msg.role == "user" else "DEX"
            lines.append(f"[{msg.created_at[11:19]}] {prefix}: {msg.content}")
        self._conv_log.setPlainText("\n\n".join(lines))

        tasks = self._lifecycle.db.list_tasks(limit=40)
        self._task_table.setRowCount(len(tasks))
        for row, task in enumerate(tasks):
            self._task_table.setItem(row, 0, QTableWidgetItem(task.task_id))
            self._task_table.setItem(row, 1, QTableWidgetItem(task.instruction))
            self._task_table.setItem(row, 2, QTableWidgetItem(task.status))
            self._task_table.setItem(row, 3, QTableWidgetItem("Yes" if task.dry_run else "No"))

    def closeEvent(self, event: object) -> None:
        self._schedule_timer.stop()
        if getattr(self, "_tray", None) is not None:
            self._tray.hide()  # type: ignore[union-attr]
        self._overlay.close()
        self._lifecycle.shutdown()
        super().closeEvent(event)  # type: ignore[arg-type]
