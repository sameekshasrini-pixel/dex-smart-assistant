"""Tests for DEX configuration loading, persistence, and defaults."""

from __future__ import annotations

from pathlib import Path

from dex.app.configuration import ConfigManager, DexConfig
from dex.storage.database import DatabaseManager


def test_config_defaults_and_roundtrip(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "test.db")
    try:
        mgr = ConfigManager(db)
        assert mgr.config.general.language == "en"
        assert mgr.config.general.interaction_mode == "wake_word"
        assert mgr.config.ai.groq_model == "openai/gpt-oss-20b"
        assert mgr.config.privacy.retain_audio_recordings is False

        mgr.config.general.language = "kn"
        mgr.config.general.dry_run_mode = True
        mgr.config.voice.tts_provider = "fish_audio"
        mgr.save()

        reloaded = ConfigManager(db)
        assert reloaded.config.general.language == "kn"
        assert reloaded.config.general.dry_run_mode is True
        assert reloaded.config.voice.tts_provider == "fish_audio"
    finally:
        db.close()


def test_config_reset_defaults(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "test.db")
    try:
        mgr = ConfigManager(db)
        mgr.config.general.language = "hi"
        mgr.save()
        reset_cfg = mgr.reset_defaults()
        assert isinstance(reset_cfg, DexConfig)
        assert reset_cfg.general.language == "en"
    finally:
        db.close()
