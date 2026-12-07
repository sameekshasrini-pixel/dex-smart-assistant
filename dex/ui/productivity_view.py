"""Productivity panel for Notes, Alarms, and Reminders."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from dex.app.lifecycle import DexLifecycle


class ProductivityView(QWidget):
    """Displays and manages persistent Notes, Alarms, and Reminders."""

    def __init__(self, lifecycle: DexLifecycle, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lifecycle = lifecycle
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # Quick add note bar
        add_card = QFrame()
        add_card.setObjectName("GlassCard")
        add_row = QHBoxLayout(add_card)
        add_row.setContentsMargins(16, 12, 16, 12)
        add_row.setSpacing(8)
        self._note_title = QLineEdit()
        self._note_title.setPlaceholderText("Note title...")
        self._note_body = QLineEdit()
        self._note_body.setPlaceholderText("Note content...")
        add_btn = QPushButton("Save Note")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self._add_note)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        add_row.addWidget(self._note_title, 1)
        add_row.addWidget(self._note_body, 2)
        add_row.addWidget(add_btn)
        add_row.addWidget(refresh_btn)
        layout.addWidget(add_card)

        # Notes table
        notes_card = QFrame()
        notes_card.setObjectName("GlassCard")
        notes_layout = QVBoxLayout(notes_card)
        notes_layout.setContentsMargins(16, 14, 16, 14)
        notes_title = QLabel("Saved Notes")
        notes_title.setObjectName("SectionTitle")
        self._notes_table = QTableWidget(0, 3)
        self._notes_table.setHorizontalHeaderLabels(["Title", "Content", "Updated"])
        self._notes_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._notes_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._notes_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._notes_table.verticalHeader().setVisible(False)
        self._notes_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        notes_layout.addWidget(notes_title)
        notes_layout.addWidget(self._notes_table)
        layout.addWidget(notes_card, 1)

        # Bottom split: Alarms + Reminders
        bottom = QHBoxLayout()
        bottom.setSpacing(14)

        alarms_card = QFrame()
        alarms_card.setObjectName("GlassCard")
        alarms_layout = QVBoxLayout(alarms_card)
        alarms_layout.setContentsMargins(16, 14, 16, 14)
        alarms_title = QLabel("Alarms")
        alarms_title.setObjectName("CardTitle")
        self._alarms_table = QTableWidget(0, 3)
        self._alarms_table.setHorizontalHeaderLabels(["Label", "Trigger Time", "Enabled"])
        self._alarms_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._alarms_table.verticalHeader().setVisible(False)
        self._alarms_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        alarms_layout.addWidget(alarms_title)
        alarms_layout.addWidget(self._alarms_table)

        rem_card = QFrame()
        rem_card.setObjectName("GlassCard")
        rem_layout = QVBoxLayout(rem_card)
        rem_layout.setContentsMargins(16, 14, 16, 14)
        rem_title = QLabel("Reminders")
        rem_title.setObjectName("CardTitle")
        self._rem_table = QTableWidget(0, 3)
        self._rem_table.setHorizontalHeaderLabels(["Message", "Remind At", "Status"])
        self._rem_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._rem_table.verticalHeader().setVisible(False)
        self._rem_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rem_layout.addWidget(rem_title)
        rem_layout.addWidget(self._rem_table)

        bottom.addWidget(alarms_card, 1)
        bottom.addWidget(rem_card, 1)
        layout.addLayout(bottom, 1)

    def _add_note(self) -> None:
        title = self._note_title.text().strip() or "Quick Note"
        body = self._note_body.text().strip()
        if not body:
            return
        self._lifecycle.notes.create(title, body)
        self._note_title.clear()
        self._note_body.clear()
        self.refresh()

    def refresh(self) -> None:
        notes = self._lifecycle.notes.list_notes(limit=50)
        self._notes_table.setRowCount(len(notes))
        for row, n in enumerate(notes):
            self._notes_table.setItem(row, 0, QTableWidgetItem(n.title))
            self._notes_table.setItem(row, 1, QTableWidgetItem(n.content))
            self._notes_table.setItem(row, 2, QTableWidgetItem(n.updated_at[:19].replace("T", " ")))

        alarms = self._lifecycle.alarms.list_alarms(only_enabled=False)
        self._alarms_table.setRowCount(len(alarms))
        for row, a in enumerate(alarms):
            self._alarms_table.setItem(row, 0, QTableWidgetItem(a.label))
            self._alarms_table.setItem(row, 1, QTableWidgetItem(a.trigger_time[:19].replace("T", " ")))
            self._alarms_table.setItem(row, 2, QTableWidgetItem("Yes" if a.enabled else "No"))

        rems = self._lifecycle.reminders.list_reminders(include_completed=True)
        self._rem_table.setRowCount(len(rems))
        for row, r in enumerate(rems):
            self._rem_table.setItem(row, 0, QTableWidgetItem(r.message))
            self._rem_table.setItem(row, 1, QTableWidgetItem(r.remind_at[:19].replace("T", " ")))
            self._rem_table.setItem(row, 2, QTableWidgetItem("Done" if r.completed else "Pending"))
