"""Permissions Centre and Audit Log UI view."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from dex.app.lifecycle import DexLifecycle
from dex.security.permissions import PermissionState


class PermissionsView(QWidget):
    """Interactive capability permissions matrix + live audit log viewer."""

    permissions_changed = Signal()

    def __init__(self, lifecycle: DexLifecycle, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lifecycle = lifecycle
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # OS Permission Banner
        os_card = QFrame()
        os_card.setObjectName("GlassCard")
        os_layout = QHBoxLayout(os_card)
        os_layout.setContentsMargins(16, 12, 16, 12)
        self._os_status_label = QLabel()
        self._os_status_label.setWordWrap(True)
        refresh_btn = QPushButton("Re-check OS & Audit")
        refresh_btn.clicked.connect(self.refresh)
        os_layout.addWidget(self._os_status_label, 1)
        os_layout.addWidget(refresh_btn)
        layout.addWidget(os_card)

        # Capability Permissions Table
        perm_card = QFrame()
        perm_card.setObjectName("GlassCard")
        perm_layout = QVBoxLayout(perm_card)
        perm_layout.setContentsMargins(16, 14, 16, 14)
        perm_title = QLabel("Capability Permissions")
        perm_title.setObjectName("SectionTitle")
        perm_sub = QLabel(
            "Restricted operations (payments, checkout submission, OTP/CAPTCHA bypass, arbitrary shell) "
            "are permanently blocked by safety policy."
        )
        perm_sub.setObjectName("MutedText")
        perm_sub.setWordWrap(True)

        self._perm_table = QTableWidget(0, 3)
        self._perm_table.setHorizontalHeaderLabels(["Capability", "Policy", "Description"])
        self._perm_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._perm_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._perm_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._perm_table.verticalHeader().setVisible(False)
        self._perm_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        perm_layout.addWidget(perm_title)
        perm_layout.addWidget(perm_sub)
        perm_layout.addWidget(self._perm_table)
        layout.addWidget(perm_card, 3)

        # Audit Log Table
        audit_card = QFrame()
        audit_card.setObjectName("GlassCard")
        audit_layout = QVBoxLayout(audit_card)
        audit_layout.setContentsMargins(16, 14, 16, 14)
        audit_title = QLabel("Security & Action Audit Log")
        audit_title.setObjectName("CardTitle")

        self._audit_table = QTableWidget(0, 5)
        self._audit_table.setHorizontalHeaderLabels(["Timestamp", "Event", "Actor", "Target", "Decision"])
        self._audit_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._audit_table.verticalHeader().setVisible(False)
        self._audit_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        audit_layout.addWidget(audit_title)
        audit_layout.addWidget(self._audit_table)
        layout.addWidget(audit_card, 2)

    def refresh(self) -> None:
        os_perm = self._lifecycle.platform.check_os_permissions()
        self._os_status_label.setText(
            f"OS ({self._lifecycle.platform.os_name}) — Microphone: {os_perm.microphone} | "
            f"Screen Capture: {os_perm.screen_capture} | Accessibility: {os_perm.accessibility}. "
            f"{os_perm.notes}"
        )

        records = self._lifecycle.permissions.list_all()
        self._perm_table.setRowCount(len(records))
        for row, rec in enumerate(records):
            cap_item = QTableWidgetItem(rec.capability)
            cap_item.setFlags(cap_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            desc_item = QTableWidgetItem(rec.description)
            desc_item.setFlags(desc_item.flags() & ~Qt.ItemFlag.ItemIsEditable)

            combo = QComboBox()
            combo.addItems(["granted", "ask", "denied"])
            combo.setCurrentText(rec.state)
            combo.currentTextChanged.connect(
                lambda new_state, c=rec.capability: self._on_permission_changed(c, new_state)
            )

            self._perm_table.setItem(row, 0, cap_item)
            self._perm_table.setCellWidget(row, 1, combo)
            self._perm_table.setItem(row, 2, desc_item)

        events = self._lifecycle.audit.recent(limit=50)
        self._audit_table.setRowCount(len(events))
        for row, ev in enumerate(events):
            self._audit_table.setItem(row, 0, QTableWidgetItem(ev.created_at[:19].replace("T", " ")))
            self._audit_table.setItem(row, 1, QTableWidgetItem(ev.event_type))
            self._audit_table.setItem(row, 2, QTableWidgetItem(ev.actor))
            self._audit_table.setItem(row, 3, QTableWidgetItem(ev.target))
            self._audit_table.setItem(row, 4, QTableWidgetItem(ev.decision))

    def _on_permission_changed(self, capability: str, new_state: str) -> None:
        self._lifecycle.permissions.set_state(capability, new_state)  # type: ignore[arg-type]
        self.refresh()
        self.permissions_changed.emit()
