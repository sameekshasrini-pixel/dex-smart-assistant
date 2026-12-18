"""Typed configuration schema and SQLite-backed persistence for DEX."""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from dex.storage.database import DatabaseManager

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover - optional fallback
    load_dotenv = None  # type: ignore[assignment]


@dataclass
class GeneralSettings:
    language: str = "en"  # "en" | "hi" | "kn"
    interaction_mode: str = "wake_word"  # wake_word | push_to_talk | hold_to_talk | always_listening | text
    launch_on_startup: bool = False
    overlay_timeout_sec: float = 8.0
    dry_run_mode: bool = False


@dataclass
class VoiceSettings:
    microphone_id: str = "default"
    recognition_mode: str = "hybrid"  # local | cloud | hybrid
    local_engine: str = "faster_whisper"  # faster_whisper | whisper_cpp | parakeet | native
    local_model: str = "base"
    cloud_provider: str = "groq"
    recognition_language: str = "auto"  # auto | en | hi | kn
    noise_sensitivity: float = 0.5
    wake_word_sensitivity: float = 0.6
    speech_timeout_sec: float = 10.0
    vad_threshold: float = 0.5
    echo_cancellation: bool = True
    speech_gating: bool = True
    tts_provider: str = "edge_tts"  # fish_audio | edge_tts | os_native
    tts_voice: str = "en-IN-NeerjaNeural"
    fish_audio_reference_id: str = ""
    fish_audio_model: str = ""
    tts_speed: float = 1.0
    tts_volume: float = 0.85
    response_length: str = "concise"  # brief | concise | detailed
    spoken_responses: bool = True


@dataclass
class AIProviderSettings:
    primary_provider: str = "groq"  # groq | gemini
    groq_model: str = "openai/gpt-oss-20b"
    gemini_model: str = "gemini-2.5-flash"
    fallback_enabled: bool = True
    confidence_threshold: float = 0.72
    request_timeout_sec: float = 20.0


@dataclass
class ComputerControlSettings:
    prefer_accessibility_api: bool = True
    confirm_clicks: bool = True
    confirm_typing: bool = True
    confirm_messaging_apps: bool = True
    confirm_file_destructive: bool = True
    app_focus_timeout_sec: float = 120.0
    gesture_port: str = "auto"
    gesture_baud: int = 9600


@dataclass
class ApplicationsSettings:
    auto_discover_apps: bool = True
    custom_app_paths: dict[str, str] = field(default_factory=dict)


@dataclass
class BrowserSettings:
    default_browser: str = "chrome"  # chrome | edge | safari | default
    search_engine: str = "google"
    headless_automation: bool = False


@dataclass
class ShoppingSettings:
    preferred_city: str = "Bengaluru"
    confirm_add_to_cart: bool = True
    allow_amazon: bool = True
    allow_instamart: bool = True
    allow_swiggy: bool = True


@dataclass
class PrivacySettings:
    retain_audio_recordings: bool = False
    store_conversation_history: bool = True
    store_task_history: bool = True
    cloud_transmission_notice: bool = True


@dataclass
class AdvancedSettings:
    log_level: str = "INFO"
    max_task_retries: int = 2
    overlay_compact_default: bool = True
    push_to_talk_shortcut: str = "Ctrl+Shift+Space"


@dataclass
class DexConfig:
    general: GeneralSettings = field(default_factory=GeneralSettings)
    voice: VoiceSettings = field(default_factory=VoiceSettings)
    ai: AIProviderSettings = field(default_factory=AIProviderSettings)
    computer: ComputerControlSettings = field(default_factory=ComputerControlSettings)
    applications: ApplicationsSettings = field(default_factory=ApplicationsSettings)
    browser: BrowserSettings = field(default_factory=BrowserSettings)
    shopping: ShoppingSettings = field(default_factory=ShoppingSettings)
    privacy: PrivacySettings = field(default_factory=PrivacySettings)
    advanced: AdvancedSettings = field(default_factory=AdvancedSettings)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DexConfig:
        return cls(
            general=_merge_dataclass(GeneralSettings, data.get("general", {})),
            voice=_merge_dataclass(VoiceSettings, data.get("voice", {})),
            ai=_merge_dataclass(AIProviderSettings, data.get("ai", {})),
            computer=_merge_dataclass(ComputerControlSettings, data.get("computer", {})),
            applications=_merge_dataclass(ApplicationsSettings, data.get("applications", {})),
            browser=_merge_dataclass(BrowserSettings, data.get("browser", {})),
            shopping=_merge_dataclass(ShoppingSettings, data.get("shopping", {})),
            privacy=_merge_dataclass(PrivacySettings, data.get("privacy", {})),
            advanced=_merge_dataclass(AdvancedSettings, data.get("advanced", {})),
        )


def _merge_dataclass(dc_cls: type[Any], values: Any) -> Any:
    instance = dc_cls()
    if not isinstance(values, dict):
        return instance
    for key, val in values.items():
        if hasattr(instance, key):
            setattr(instance, key, val)
    return instance


def load_env_file(env_path: Path | None = None) -> None:
    """Load environment variables from `.env` if present without overriding real env vars."""
    if load_dotenv is None:
        return
    if env_path is not None and env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)
        return
    default_env = Path.cwd() / ".env"
    if default_env.exists():
        load_dotenv(dotenv_path=default_env, override=False)
        return
    if getattr(sys, "frozen", False):
        exe_env = Path(sys.executable).resolve().parent / ".env"
        if exe_env.exists():
            load_dotenv(dotenv_path=exe_env, override=False)


class ConfigManager:
    """Loads, validates, and persists DexConfig in SQLite."""

    CONFIG_KEY = "dex_config_v1"

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self.config = self.load()

    def load(self) -> DexConfig:
        raw = self._db.get_setting(self.CONFIG_KEY)
        if isinstance(raw, dict):
            cfg = DexConfig.from_dict(raw)
        else:
            cfg = DexConfig()
            self._db.set_setting(self.CONFIG_KEY, cfg.to_dict())

        # Optional environment overrides
        env_level = os.environ.get("DEX_LOG_LEVEL", "").strip()
        if env_level:
            cfg.advanced.log_level = env_level.upper()
        return cfg

    def save(self, config: DexConfig | None = None) -> DexConfig:
        if config is not None:
            self.config = config
        self._db.set_setting(self.CONFIG_KEY, self.config.to_dict())
        return self.config

    def reset_defaults(self) -> DexConfig:
        self.config = DexConfig()
        return self.save(self.config)
