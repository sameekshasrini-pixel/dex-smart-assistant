"""Tests for PyInstaller packaging spec and build helper."""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest


def _load_build_module() -> object:
    build_path = Path(__file__).resolve().parent.parent / "packaging" / "build.py"
    spec = importlib.util.spec_from_file_location("dex_packaging_build", build_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pyinstaller_spec_syntax_and_bundle_metadata() -> None:
    spec_path = Path(__file__).resolve().parent.parent / "packaging" / "dex.spec"
    src = spec_path.read_text(encoding="utf-8")
    ast.parse(src, filename=str(spec_path))
    assert "NSMicrophoneUsageDescription" in src
    assert "NSScreenCaptureUsageDescription" in src
    assert "NSAppleEventsUsageDescription" in src
    assert "DEX.app" in src


def test_build_script_paths_and_missing_pyinstaller(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    build_mod = _load_build_module()
    args = build_mod.parse_args(["--onefile", "--clean", "--check"])  # type: ignore[attr-defined]
    assert args.onefile is True
    assert args.clean is True
    assert args.check is True

    monkeypatch.setattr(sys, "platform", "win32")
    assert build_mod.built_executable_path(tmp_path, onefile=False) == tmp_path / "DEX" / "DEX.exe"
    assert build_mod.built_executable_path(tmp_path, onefile=True) == tmp_path / "DEX.exe"

    monkeypatch.setattr(sys, "platform", "darwin")
    assert build_mod.built_executable_path(tmp_path, onefile=False) == tmp_path / "DEX.app" / "Contents" / "MacOS" / "DEX"

    monkeypatch.setitem(sys.modules, "PyInstaller", None)  # type: ignore[arg-type]
    assert build_mod.main([]) == 1
