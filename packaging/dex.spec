# -*- mode: python ; coding: utf-8 -*-
"""Cross-platform PyInstaller spec for DEX (Windows EXE & macOS .app bundle)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT_DIR = Path(SPECPATH).resolve().parent
ENTRY_SCRIPT = ROOT_DIR / "dex" / "app" / "main.py"
ASSETS_DIR = ROOT_DIR / "assets"
ONEFILE = os.environ.get("DEX_ONEFILE", "").strip() == "1"

datas: list[tuple[str, str]] = []
if ASSETS_DIR.exists():
    datas.append((str(ASSETS_DIR), "assets"))

hiddenimports: list[str] = [
    *collect_submodules("dex"),
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtMultimedia",
    "keyring.backends",
]

for optional_pkg in (
    "faster_whisper",
    "ctranslate2",
    "edge_tts",
    "sounddevice",
    "av",
    "groq",
    "google.genai",
    "playwright",
    "pyautogui",
    "PIL",
):
    try:
        datas.extend(collect_data_files(optional_pkg))
        hiddenimports.extend(collect_submodules(optional_pkg))
    except Exception:
        pass

if sys.platform == "win32":
    hiddenimports.extend(["keyring.backends.Windows", "winreg", "winsound"])
elif sys.platform == "darwin":
    hiddenimports.extend(["keyring.backends.macOS"])

block_cipher = None

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "pytestqt"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if ONEFILE and sys.platform != "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name="DEX",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="DEX",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name="DEX",
    )

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="DEX.app",
        icon=None,
        bundle_identifier="com.dex.assistant",
        info_plist={
            "CFBundleName": "DEX",
            "CFBundleDisplayName": "DEX",
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription": "DEX uses the microphone for wake-word detection and voice commands.",
            "NSScreenCaptureUsageDescription": "DEX captures the screen for visual understanding and UI target detection.",
            "NSAppleEventsUsageDescription": "DEX uses Accessibility and Apple Events to control desktop apps on your command.",
        },
    )
