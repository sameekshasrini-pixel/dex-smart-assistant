"""Floating translucent voice transcription popup (9-state, non-focus-stealing)."""

from __future__ import annotations

import math
from enum import Enum

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class OverlayState(str, Enum):
    """All 9 popup states defined in PRD Section 2.2."""

    IDLE = "idle"
    WAKE_DETECTED = "wake_detected"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    THINKING = "thinking"
    EXECUTING = "executing"
    COMPLETED = "completed"
    ERROR = "error"
    CONFIRMATION_REQUIRED = "confirmation_required"


STATE_STYLE: dict[OverlayState, tuple[str, str]] = {
    OverlayState.IDLE: ("IDLE", "#94A3B8"),
    OverlayState.WAKE_DETECTED: ("HEY DEX DETECTED", "#22D3EE"),
    OverlayState.LISTENING: ("LISTENING...", "#EF4444"),
    OverlayState.TRANSCRIBING: ("TRANSCRIBING...", "#FACC15"),
    OverlayState.THINKING: ("UNDERSTANDING COMMAND...", "#3B82F6"),
    OverlayState.EXECUTING: ("EXECUTING...", "#A855F7"),
    OverlayState.COMPLETED: ("ACTION COMPLETED", "#22C55E"),
    OverlayState.ERROR: ("ERROR", "#F97316"),
    OverlayState.CONFIRMATION_REQUIRED: ("CONFIRMATION REQUIRED", "#F59E0B"),
}


class WaveformWidget(QWidget):
    """Lightweight animated audio waveform indicator responsive to live mic RMS."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(72, 22)
        self._phase = 0.0
        self._active = False
        self._level = 0.5
        self._color = QColor("#94A3B8")

    def set_state(self, active: bool, hex_color: str) -> None:
        self._active = active
        self._color = QColor(hex_color)
        self.update()

    def set_audio_level(self, rms: float) -> None:
        self._level = max(0.15, min(1.0, rms * 6.0))
        self.update()

    def advance(self) -> None:
        if self._active:
            self._phase += 0.45
            self.update()

    def paintEvent(self, event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self._color)
        pen.setWidth(3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)

        bars = 9
        spacing = self.width() / (bars + 1)
        mid_y = self.height() / 2.0
        for idx in range(bars):
            x = int(spacing * (idx + 1))
            if self._active:
                amp = 2.5 + (7.5 * self._level) * abs(math.sin(self._phase + idx * 0.65))
            else:
                amp = 2.5
            painter.drawLine(x, int(mid_y - amp), x, int(mid_y + amp))


class FloatingOverlay(QWidget):
    """Always-on-top, non-focus-stealing, draggable translucent popup with confirmation buttons."""

    cancelled = Signal()
    confirmed = Signal(bool)

    def __init__(
        self,
        timeout_sec: float = 8.0,
        compact_default: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._timeout_sec = timeout_sec
        self._compact = compact_default
        self._drag_offset: QPoint | None = None
        self._has_user_moved: bool = False
        self._state = OverlayState.IDLE

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._build_ui()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(65)
        self._anim_timer.timeout.connect(self._waveform.advance)
        self._anim_timer.start()

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._on_timeout_idle)

        self.set_state(OverlayState.IDLE, "Say 'Hey DEX' or preview states from Dashboard")

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 6, 6, 6)

        self._card = QFrame(self)
        self._card.setObjectName("OverlayCard")
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(14, 10, 14, 10)
        card_layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setFixedWidth(14)
        self._status_label = QLabel("IDLE")
        self._status_label.setStyleSheet("font-weight: 700; font-size: 11px; letter-spacing: 0.6px;")

        self._waveform = WaveformWidget(self._card)

        self._expand_btn = QPushButton("▾" if self._compact else "▴")
        self._expand_btn.setObjectName("OverlayIconBtn")
        self._expand_btn.setFixedSize(24, 24)
        self._expand_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._expand_btn.setToolTip("Toggle compact / expanded view")
        self._expand_btn.clicked.connect(self.toggle_compact)

        self._cancel_btn = QPushButton("✕")
        self._cancel_btn.setObjectName("OverlayIconBtn")
        self._cancel_btn.setFixedSize(24, 24)
        self._cancel_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._cancel_btn.setToolTip("Cancel current command")
        self._cancel_btn.clicked.connect(self._handle_cancel)

        header.addWidget(self._dot)
        header.addWidget(self._status_label, 1)
        header.addWidget(self._waveform)
        header.addWidget(self._expand_btn)
        header.addWidget(self._cancel_btn)

        self._transcript_label = QLabel("")
        self._transcript_label.setWordWrap(True)
        self._transcript_label.setStyleSheet("color: #F8FAFC; font-size: 13px; font-weight: 500;")

        self._detail_label = QLabel("")
        self._detail_label.setWordWrap(True)
        self._detail_label.setStyleSheet("color: #94A3B8; font-size: 11px;")

        self._confirm_row = QWidget(self._card)
        confirm_layout = QHBoxLayout(self._confirm_row)
        confirm_layout.setContentsMargins(0, 4, 0, 0)
        confirm_layout.setSpacing(8)
        self._approve_btn = QPushButton("Approve")
        self._approve_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._approve_btn.clicked.connect(lambda: self.confirmed.emit(True))
        self._decline_btn = QPushButton("Decline")
        self._decline_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._decline_btn.clicked.connect(lambda: self.confirmed.emit(False))
        confirm_layout.addStretch(1)
        confirm_layout.addWidget(self._decline_btn)
        confirm_layout.addWidget(self._approve_btn)
        self._confirm_row.setVisible(False)

        card_layout.addLayout(header)
        card_layout.addWidget(self._transcript_label)
        card_layout.addWidget(self._detail_label)
        card_layout.addWidget(self._confirm_row)
        root_layout.addWidget(self._card)

        self._apply_compact_geometry()

    def _apply_compact_geometry(self) -> None:
        self._detail_label.setVisible(not self._compact)
        self._expand_btn.setText("▾" if self._compact else "▴")
        target_w = 400 if self._compact else 480
        self.setMinimumWidth(target_w)
        self.setMaximumWidth(target_w)
        if self.layout() is not None:
            self.layout().activate()
        hint = self.sizeHint()
        self.resize(target_w, max(80, hint.height()))

    @property
    def current_state(self) -> OverlayState:
        return self._state

    @property
    def is_compact(self) -> bool:
        return self._compact

    def toggle_compact(self) -> None:
        self._compact = not self._compact
        self._apply_compact_geometry()

    def set_timeout(self, timeout_sec: float) -> None:
        self._timeout_sec = max(1.0, float(timeout_sec))

    def position_top_center(self, only_if_unmoved: bool = True) -> None:
        """Place the overlay cleanly near the top-center of the primary screen."""
        if only_if_unmoved and self._has_user_moved:
            return
        from PySide6.QtGui import QGuiApplication

        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.center().x() - self.width() // 2
        y = geo.top() + 36
        self.move(x, y)

    def ensure_topmost_windows(self) -> None:
        """Reinforce HWND_TOPMOST without activating or stealing focus on Windows."""
        import sys

        if sys.platform != "win32":
            return
        try:
            import ctypes
            from PySide6.QtGui import QGuiApplication

            if QGuiApplication.platformName() == "offscreen":
                return
            hwnd = int(self.winId())
            HWND_TOPMOST = -1
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOACTIVATE = 0x0010
            SWP_SHOWWINDOW = 0x0040
            ctypes.windll.user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
        except Exception:
            pass

    def set_audio_level(self, rms: float) -> None:
        self._waveform.set_audio_level(rms)

    def set_state(
        self,
        state: OverlayState,
        transcript: str = "",
        detail: str = "",
        auto_reset: bool = False,
    ) -> None:
        self._state = state
        label_text, color = STATE_STYLE[state]
        self._status_label.setText(label_text)
        self._status_label.setStyleSheet(
            f"color: {color}; font-weight: 700; font-size: 11px; letter-spacing: 0.6px;"
        )
        self._dot.setStyleSheet(f"color: {color}; font-size: 13px;")
        self._card.setStyleSheet(
            f"""
            QFrame#OverlayCard {{
                background-color: rgba(13, 19, 33, 0.92);
                border: 1.5px solid {color};
                border-radius: 16px;
            }}
            QPushButton {{
                background-color: rgba(30, 41, 59, 0.85);
                color: #CBD5E1;
                border: 1px solid rgba(148, 163, 184, 0.25);
                border-radius: 12px;
                padding: 4px 10px;
                font-size: 11px;
            }}
            QPushButton#OverlayIconBtn {{
                padding: 0px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: rgba(51, 65, 85, 0.95);
            }}
            """
        )

        animated = state in (
            OverlayState.WAKE_DETECTED,
            OverlayState.LISTENING,
            OverlayState.TRANSCRIBING,
            OverlayState.THINKING,
            OverlayState.EXECUTING,
        )
        self._waveform.set_state(animated, color)
        self._transcript_label.setText(transcript or "Ready.")
        self._detail_label.setText(detail or f"State: {state.value}")
        self._confirm_row.setVisible(state == OverlayState.CONFIRMATION_REQUIRED)
        if self.layout() is not None:
            self.layout().activate()
        hint = self.sizeHint()
        self.resize(self.width(), max(80, hint.height()))

        self._idle_timer.stop()
        if auto_reset and state in (OverlayState.COMPLETED, OverlayState.ERROR):
            self._idle_timer.start(int(self._timeout_sec * 1000))

    def _on_timeout_idle(self) -> None:
        self.set_state(OverlayState.IDLE, "Ready.")

    def _handle_cancel(self) -> None:
        self.set_state(OverlayState.IDLE, "Cancelled by user.")
        self.cancelled.emit()
        self.hide()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._has_user_moved = True
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event: object) -> None:
        self._anim_timer.stop()
        self._idle_timer.stop()
        super().closeEvent(event)  # type: ignore[arg-type]
