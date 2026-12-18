"""Application lifecycle coordinator uniting Voice, AI, Computer-Use, Automation, Productivity, and Shopping."""

from __future__ import annotations

import json
import os
import socket
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from dex.ai.conversation import ConversationMemory
from dex.ai.intent_router import IntentRouter
from dex.app.configuration import ConfigManager, DexConfig, load_env_file
from dex.app.logging_setup import configure_logging
from dex.automation.confirmations import ConfirmationCoordinator, ConfirmationRequest
from dex.automation.models import TaskPlan, TaskStatus
from dex.automation.task_executor import TaskExecutor
from dex.automation.task_planner import TaskPlanner
from dex.browser.browser_controller import BrowserController
from dex.computer.accessibility import AccessibilityInspector
from dex.computer.apps import AppManager
from dex.computer.gestures import GestureController
from dex.computer.keyboard import KeyboardController
from dex.computer.mouse import MouseController
from dex.computer.screen_capture import ScreenCaptureService
from dex.computer.screen_vision import ScreenVisionAnalyzer
from dex.computer.target_detection import TargetDetector
from dex.platforms.base import PlatformAdapter
from dex.platforms.factory import get_platform_adapter
from dex.productivity.alarms import AlarmsService
from dex.productivity.files import SafeFileManager
from dex.productivity.notes import NotesService
from dex.productivity.reminders import RemindersService
from dex.productivity.weather import WeatherService
from dex.security.audit_log import AuditLogger
from dex.security.permissions import PermissionManager
from dex.security.secrets import SecretManager
from dex.shopping.shopping_manager import ShoppingManager
from dex.storage.database import DatabaseManager
from dex.storage.models import ConversationMessage, TaskRecord
from dex.voice.pipeline import VoicePipeline
from dex.voice.transcription import TranscriptionResult


@dataclass(frozen=True, slots=True)
class RuntimeStatus:
    """Live snapshot of DEX system & provider health for UI indicators."""

    online: bool
    microphone_enabled: bool
    listening_mode: str
    groq_configured: bool
    gemini_configured: bool
    fish_audio_configured: bool
    weather_configured: bool
    emergency_stopped: bool
    os_name: str
    primary_modifier: str
    gestures_enabled: bool = False
    gesture_status: str = "Off"


class DexLifecycle:
    """Initializes, coordinates, and gracefully shuts down all DEX subsystems."""

    def __init__(
        self,
        data_dir: Path | None = None,
        platform_override: str | None = None,
        use_keyring: bool = True,
        env_file: Path | None = None,
        simulate_os_actions: bool = False,
    ) -> None:
        load_env_file(env_file)
        self.platform: PlatformAdapter = get_platform_adapter(platform_override)

        env_data_dir = os.environ.get("DEX_DATA_DIR", "").strip()
        self.data_dir = data_dir or (Path(env_data_dir) if env_data_dir else self.platform.get_data_dir())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir = self.data_dir / "logs"
        self.db_path = self.data_dir / "dex.db"

        self.secrets = SecretManager(use_keyring=use_keyring)
        self.db = DatabaseManager(self.db_path)
        self.config_manager = ConfigManager(self.db)
        self.logger = configure_logging(
            log_dir=self.log_dir,
            level=self.config.advanced.log_level,
            secret_provider=self.secrets.active_secret_values,
        )
        self.audit = AuditLogger(self.db)
        self.permissions = PermissionManager(self.db, self.audit)

        # Phase 3: AI Brain
        self.memory = ConversationMemory(self.db, self.config)
        self.router = IntentRouter(self.config, self.secrets, self.permissions, self.memory)

        # Phase 4: Computer-Use & Browser
        self.capture = ScreenCaptureService(self.platform, self.permissions)
        self.accessibility = AccessibilityInspector(self.platform, self.permissions)
        self.vision = ScreenVisionAnalyzer(
            self.config, self.permissions, self.capture, self.accessibility, self.router.gemini
        )
        self.targets = TargetDetector(
            self.config, self.permissions, self.capture, self.accessibility, self.router.gemini
        )
        self.mouse = MouseController(self.platform, self.permissions, self.capture, simulate=simulate_os_actions)
        self.keyboard = KeyboardController(self.platform, self.permissions, simulate=simulate_os_actions)
        self.gestures = GestureController(
            self.config,
            self.permissions,
            self.mouse,
            self.platform,
            simulate=simulate_os_actions,
        )
        self.apps = AppManager(self.config, self.platform, simulate=simulate_os_actions)
        self.browser = BrowserController(
            self.config, self.permissions, self.apps, self.keyboard, self.mouse, simulate=simulate_os_actions
        )

        # Phase 6: Productivity
        self.notes = NotesService(self.db)
        self.alarms = AlarmsService(self.db)
        self.reminders = RemindersService(self.db)
        self.weather = WeatherService(self.config, self.secrets)
        self.files = SafeFileManager(self.platform, self.permissions)

        # Phase 7: Shopping
        self.shopping = ShoppingManager(
            self.config,
            self.permissions,
            self.audit,
            self.browser,
            profile_dir=self.data_dir / "browser_profile",
            apps=self.apps,
            mouse=self.mouse,
            keyboard=self.keyboard,
            targets=self.targets,
            capture=self.capture,
            gemini=self.router.gemini,
        )

        # Phase 5: Task Automation
        self.confirmations = ConfirmationCoordinator(self.config, self.permissions)
        self.planner = TaskPlanner(self.confirmations)
        self.executor = TaskExecutor(
            config=self.config,
            db=self.db,
            audit=self.audit,
            permissions=self.permissions,
            confirmations=self.confirmations,
            router=self.router,
            apps=self.apps,
            mouse=self.mouse,
            keyboard=self.keyboard,
            vision=self.vision,
            targets=self.targets,
            browser=self.browser,
            notes=self.notes,
            alarms=self.alarms,
            reminders=self.reminders,
            weather=self.weather,
            files=self.files,
            shopping=self.shopping,
        )

        # Phase 2: Voice Pipeline
        self.voice = VoicePipeline(
            config=self.config,
            platform=self.platform,
            secrets=self.secrets,
            permissions=self.permissions,
            on_command=self._on_voice_command,
        )

        self.microphone_enabled: bool = False
        self.gestures_enabled: bool = False
        self.emergency_stopped: bool = False
        self._started: bool = False
        self.last_plan: TaskPlan | None = None
        self.on_voice_result: Callable[[str, str, str], None] | None = None

    @property
    def config(self) -> DexConfig:
        return self.config_manager.config

    def startup(self) -> None:
        """Start core services and emit startup audit entry."""
        if self._started:
            return
        self._started = True
        self.emergency_stopped = False
        self.audit.record(
            event_type="app_startup",
            actor="system",
            target=self.platform.os_name,
            decision="allowed",
            details={"data_dir": str(self.data_dir)},
        )
        self.logger.info(
            "DEX lifecycle started (os=%s, modifier=%s, data_dir=%s)",
            self.platform.os_name,
            self.platform.primary_modifier,
            self.data_dir,
        )

    def shutdown(self) -> None:
        """Stop voice pipeline, gesture listener, flush state, and close database cleanly."""
        self.voice.stop()
        try:
            self.gestures.stop()
        except Exception:
            pass
        self.gestures_enabled = False
        try:
            self.shopping.close()
        except Exception:
            pass
        try:
            self.capture._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        if self._started:
            self.audit.record(
                event_type="app_shutdown",
                actor="system",
                target=self.platform.os_name,
                decision="allowed",
            )
            self._started = False
        self.db.close()

    def check_network_online(self, timeout: float = 0.6) -> bool:
        """Lightweight reachability check without external HTTP payloads."""
        try:
            with socket.create_connection(("1.1.1.1", 53), timeout=timeout):
                return True
        except OSError:
            return False

    def get_status(self, probe_network: bool = False) -> RuntimeStatus:
        """Return current system status for dashboard indicators."""
        online = self.check_network_online() if probe_network else False
        return RuntimeStatus(
            online=online,
            microphone_enabled=self.microphone_enabled,
            listening_mode=self.config.general.interaction_mode,
            groq_configured=self.secrets.get_status("GROQ_API_KEY").configured,
            gemini_configured=self.secrets.get_status("GEMINI_API_KEY").configured,
            fish_audio_configured=self.secrets.get_status("FISH_AUDIO_API_KEY").configured,
            weather_configured=self.secrets.get_status("OPENWEATHER_API_KEY").configured,
            emergency_stopped=self.emergency_stopped,
            os_name=self.platform.os_name,
            primary_modifier=self.platform.primary_modifier,
            gestures_enabled=self.gestures_enabled,
            gesture_status=self.gestures.status,
        )

    def set_gestures_enabled(self, enabled: bool) -> tuple[bool, str]:
        """Toggle APDS-9960 hardware gesture control respecting permissions."""
        if enabled:
            ok, msg = self.gestures.start()
            if not ok:
                return False, msg
            self.gestures_enabled = True
            self.emergency_stopped = False
        else:
            self.gestures.stop()
            self.gestures_enabled = False
            msg = "Gesture control stopped."

        self.audit.record(
            event_type="gestures_toggle",
            actor="user",
            target="apds9960_gestures",
            decision="allowed",
            details={"enabled": enabled, "port": self.gestures.connected_port},
        )
        return True, msg

    def set_microphone_enabled(self, enabled: bool) -> tuple[bool, str]:
        """Toggle microphone capture respecting the permission gate."""
        if enabled and self.permissions.get_state("microphone") == "denied":
            self.audit.record(
                event_type="microphone_toggle",
                actor="user",
                target="microphone",
                decision="denied",
            )
            return False, "Microphone permission is set to 'denied' in Permissions Centre."

        if enabled:
            ok, mode_note = self.voice.start()
            if not ok:
                return False, mode_note
            self.microphone_enabled = True
            self.emergency_stopped = False
        else:
            self.voice.stop()
            self.microphone_enabled = False
            mode_note = "Microphone muted."

        self.audit.record(
            event_type="microphone_toggle",
            actor="user",
            target="microphone",
            decision="allowed",
            details={"enabled": enabled},
        )
        return True, mode_note

    def trigger_emergency_stop(self) -> None:
        """Immediately halt active tasks, gestures, and disable microphone listening."""
        self.emergency_stopped = True
        self.microphone_enabled = False
        self.gestures_enabled = False
        self.voice.stop()
        self.gestures.stop()
        self.executor.request_stop()
        self.audit.record(
            event_type="emergency_stop",
            actor="user",
            target="all_automation",
            decision="blocked",
        )
        self.logger.warning("Emergency STOP triggered by user.")

    def clear_emergency_stop(self) -> None:
        """Resume normal readiness after an emergency stop."""
        self.emergency_stopped = False
        self.executor.clear_stop()
        self.audit.record(
            event_type="emergency_stop_cleared",
            actor="user",
            target="all_automation",
            decision="allowed",
        )

    def _on_voice_command(self, result: TranscriptionResult) -> None:
        low = result.text.strip().lower()
        if low in ("stop", "stop dex", "hey dex stop", "hey dex, stop", "cancel", "abort", "stop task", "stop command"):
            self.trigger_emergency_stop()
            if self.on_voice_result is not None:
                try:
                    self.on_voice_result(result.text, "Emergency Stop activated. Active task halted.", TaskStatus.CANCELLED.value)
                except Exception:
                    pass
            return

        def _exec_and_notify() -> None:
            reply, record = self.submit_text_command(result.text, source="voice", language=result.language)
            if self.on_voice_result is not None:
                try:
                    self.on_voice_result(result.text, reply, record.status)
                except Exception:
                    pass
            if self.config.voice.spoken_responses and reply.strip():
                tts_lang = self.config.general.language if self.config.general.language in ("hi", "kn") else result.language
                self.voice.tts.speak(reply, language=tts_lang)

        if self.apps.simulate:
            _exec_and_notify()
        else:
            import threading

            threading.Thread(target=_exec_and_notify, daemon=True, name="dex-voice-cmd").start()

    def submit_text_command(
        self,
        text: str,
        source: str = "text",
        language: str | None = None,
        confirm_callback: Callable[[ConfirmationRequest], bool] | None = None,
    ) -> tuple[str, TaskRecord]:
        """Route, plan, and execute a natural-language command across all DEX subsystems."""
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Command text cannot be empty.")

        lang = language or self.config.general.language
        self.memory.add_turn("user", cleaned, language=lang, source=source)

        lowered = cleaned.lower()
        if lowered in ("stop", "stop dex", "hey dex stop", "hey dex, stop", "cancel", "abort", "stop task", "stop command"):
            self.trigger_emergency_stop()
            reply = "Emergency Stop activated. Microphone disabled and active execution halted."
            record = TaskRecord(
                task_id=f"task-{uuid.uuid4().hex[:8]}",
                instruction=cleaned,
                status=TaskStatus.CANCELLED.value,
                steps_json=json.dumps([{"step": "emergency_stop", "status": "completed"}]),
                current_step=1,
                requires_confirmation=False,
                dry_run=self.config.general.dry_run_mode,
                result_summary=reply,
            )
            if self.config.privacy.store_task_history:
                self.db.upsert_task(record)
            self.memory.add_turn("assistant", reply, language=lang, source=source)
            return reply, record

        if self.emergency_stopped:
            self.clear_emergency_stop()
        else:
            # Ensure stale stop flags from a cancelled overlay/prior task never block new commands
            self.executor.clear_stop()

        if confirm_callback is not None:
            self.confirmations.set_callback(confirm_callback)

        intent_res, assessment = self.router.route(cleaned, focused_app=self.apps.get_focused_app())
        if not assessment.executable:
            reply = assessment.clarification_question
            record = TaskRecord(
                task_id=f"task-{uuid.uuid4().hex[:8]}",
                instruction=cleaned,
                status=TaskStatus.PAUSED.value,
                steps_json="[]",
                current_step=0,
                requires_confirmation=False,
                dry_run=self.config.general.dry_run_mode,
                result_summary=reply,
            )
            if self.config.privacy.store_task_history:
                self.db.upsert_task(record)
            self.memory.add_turn("assistant", reply, language=lang, source=source)
            return reply, record

        plan = self.planner.create_plan(intent_res, dry_run=self.config.general.dry_run_mode)
        executed = self.executor.execute(plan)
        self.last_plan = executed
        self.voice.refresh_settings()
        reply = executed.result or intent_res.reply_text or "Completed."
        self.memory.add_turn("assistant", reply, language=lang, source=source)
        return reply, executed.to_task_record()

    def resolve_pending_confirmation(self, approved: bool) -> tuple[str, TaskRecord] | None:
        """Approve or reject a paused confirmation step and return updated reply + record."""
        plan = self.executor.resolve_pending_confirmation(approved)
        if plan is None:
            return None
        self.last_plan = plan
        reply = plan.result or "Completed."
        self.memory.add_turn("assistant", reply, language=self.config.general.language, source="text")
        return reply, plan.to_task_record()
