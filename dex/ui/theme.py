"""Dark glassmorphism theme and QSS definitions for DEX."""

from __future__ import annotations

DARK_GLASS_QSS = """
QMainWindow, QWidget#RootSurface {
    background-color: #090D16;
    color: #E2E8F0;
    font-family: "Segoe UI", "SF Pro Display", "Inter", sans-serif;
    font-size: 13px;
}

QFrame#NavRail {
    background-color: rgba(15, 23, 42, 0.92);
    border-right: 1px solid rgba(148, 163, 184, 0.14);
}

QFrame#TopStatusBar {
    background-color: rgba(15, 23, 42, 0.85);
    border-bottom: 1px solid rgba(148, 163, 184, 0.14);
}

QFrame#GlassCard {
    background-color: rgba(20, 29, 48, 0.78);
    border: 1px solid rgba(125, 162, 255, 0.18);
    border-radius: 14px;
}

QLabel#SectionTitle {
    color: #F8FAFC;
    font-size: 16px;
    font-weight: 600;
}

QLabel#CardTitle {
    color: #CBD5E1;
    font-size: 13px;
    font-weight: 600;
}

QLabel#MutedText {
    color: #94A3B8;
    font-size: 12px;
}

QLabel#StatusPill {
    background-color: rgba(30, 41, 59, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.22);
    border-radius: 11px;
    padding: 4px 10px;
    font-size: 12px;
    color: #E2E8F0;
}

QPushButton {
    background-color: rgba(30, 41, 59, 0.9);
    color: #E2E8F0;
    border: 1px solid rgba(148, 163, 184, 0.24);
    border-radius: 9px;
    padding: 7px 14px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: rgba(51, 65, 85, 0.95);
    border-color: rgba(96, 165, 250, 0.5);
}

QPushButton:pressed {
    background-color: rgba(30, 58, 138, 0.65);
}

QPushButton#PrimaryButton {
    background-color: #2563EB;
    border: 1px solid #3B82F6;
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #1D4ED8;
}

QPushButton#DangerButton {
    background-color: rgba(185, 28, 28, 0.88);
    border: 1px solid rgba(248, 113, 113, 0.55);
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton#DangerButton:hover {
    background-color: #DC2626;
}

QPushButton#NavButton {
    text-align: left;
    padding: 10px 14px;
    border-radius: 10px;
    background-color: transparent;
    border: 1px solid transparent;
    color: #94A3B8;
    font-weight: 500;
}

QPushButton#NavButton:hover {
    background-color: rgba(51, 65, 85, 0.45);
    color: #F8FAFC;
}

QPushButton#NavButton[active="true"] {
    background-color: rgba(37, 99, 235, 0.24);
    border: 1px solid rgba(96, 165, 250, 0.45);
    color: #F8FAFC;
    font-weight: 600;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: rgba(10, 15, 28, 0.9);
    color: #F1F5F9;
    border: 1px solid rgba(148, 163, 184, 0.25);
    border-radius: 8px;
    padding: 6px 10px;
    selection-background-color: #2563EB;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus {
    border-color: #3B82F6;
}

QListWidget, QTableWidget {
    background-color: rgba(10, 15, 28, 0.72);
    color: #E2E8F0;
    border: 1px solid rgba(148, 163, 184, 0.16);
    border-radius: 10px;
    gridline-color: rgba(148, 163, 184, 0.1);
}

QHeaderView::section {
    background-color: rgba(15, 23, 42, 0.95);
    color: #94A3B8;
    border: none;
    border-bottom: 1px solid rgba(148, 163, 184, 0.18);
    padding: 6px 8px;
    font-weight: 600;
}

QCheckBox {
    spacing: 8px;
    color: #E2E8F0;
}

QScrollArea {
    border: none;
    background: transparent;
}
"""
