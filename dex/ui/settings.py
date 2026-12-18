"""10-page Settings view wired directly to ConfigManager and SecretManager."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dex.app.configuration import DexConfig
from dex.app.lifecycle import DexLifecycle
from dex.security.secrets import KNOWN_SECRET_KEYS


SETTINGS_CATEGORIES: tuple[str, ...] = (
    "General",
    "Voice",
    "AI Providers",
    "Computer Control",
    "Applications",
    "Browser",
    "Shopping",
    "Privacy",
    "Permissions",
    "Advanced",
)


class SettingsView(QWidget):
    """Full 10-page settings manager matching PRD Section 11.4."""

    settings_saved = Signal()
    open_permissions_requested = Signal()
    history_cleared = Signal()

    def __init__(self, lifecycle: DexLifecycle, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lifecycle = lifecycle
        self._secret_inputs: dict[str, QLineEdit] = {}
        self._secret_status_labels: dict[str, QLabel] = {}
        self._build_ui()
        self.load_from_config()

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)

        self._category_list = QListWidget()
        self._category_list.addItems(list(SETTINGS_CATEGORIES))
        self._category_list.setFixedWidth(190)
        self._category_list.setCurrentRow(0)

        right_col = QVBoxLayout()
        right_col.setSpacing(10)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._wrap_scroll(self._build_general_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_voice_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_ai_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_computer_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_apps_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_browser_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_shopping_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_privacy_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_permissions_summary_page()))
        self._stack.addWidget(self._wrap_scroll(self._build_advanced_page()))

        self._category_list.currentRowChanged.connect(self._stack.setCurrentIndex)

        footer = QHBoxLayout()
        self._save_status = QLabel("")
        self._save_status.setObjectName("MutedText")
        reset_btn = QPushButton("Reset Defaults")
        reset_btn.clicked.connect(self._reset_defaults)
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self.save_to_config)

        footer.addWidget(self._save_status, 1)
        footer.addWidget(reset_btn)
        footer.addWidget(save_btn)

        right_col.addWidget(self._stack, 1)
        right_col.addLayout(footer)

        outer.addWidget(self._category_list)
        outer.addLayout(right_col, 1)

    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        return scroll

    def _make_card_form(self, title: str) -> tuple[QFrame, QFormLayout]:
        card = QFrame()
        card.setObjectName("GlassCard")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(18, 16, 18, 16)
        vbox.setSpacing(12)
        lbl = QLabel(title)
        lbl.setObjectName("SectionTitle")
        form = QFormLayout()
        form.setSpacing(10)
        vbox.addWidget(lbl)
        vbox.addLayout(form)
        vbox.addStretch(1)
        return card, form

    # 1. General
    def _build_general_page(self) -> QWidget:
        card, form = self._make_card_form("General Settings")
        self._gen_language = QComboBox()
        self._gen_language.addItems(["en", "hi", "kn"])
        self._gen_mode = QComboBox()
        self._gen_mode.addItems(["wake_word", "push_to_talk", "hold_to_talk", "always_listening", "text"])
        self._gen_startup = QCheckBox("Launch DEX automatically on OS login")
        self._gen_timeout = QDoubleSpinBox()
        self._gen_timeout.setRange(2.0, 60.0)
        self._gen_dry_run = QCheckBox("Enable Dry-Run mode (preview task plans without executing)")

        form.addRow("Default Language (EN / HI / KN):", self._gen_language)
        form.addRow("Voice Interaction Mode:", self._gen_mode)
        form.addRow("Floating Popup Timeout (sec):", self._gen_timeout)
        form.addRow("", self._gen_startup)
        form.addRow("", self._gen_dry_run)
        return card

    # 2. Voice
    def _build_voice_page(self) -> QWidget:
        card, form = self._make_card_form("Voice, Speech Recognition & Output")
        self._voice_mic = QLineEdit()
        self._voice_rec_mode = QComboBox()
        self._voice_rec_mode.addItems(["hybrid", "local", "cloud"])
        self._voice_local_engine = QComboBox()
        self._voice_local_engine.addItems(["faster_whisper", "whisper_cpp", "parakeet", "native"])
        self._voice_local_model = QComboBox()
        self._voice_local_model.addItems(["tiny", "base", "small", "medium"])
        self._voice_lang = QComboBox()
        self._voice_lang.addItems(["auto", "en", "hi", "kn"])
        self._voice_noise = QDoubleSpinBox()
        self._voice_noise.setRange(0.0, 1.0)
        self._voice_noise.setSingleStep(0.05)
        self._voice_wake_sens = QDoubleSpinBox()
        self._voice_wake_sens.setRange(0.1, 1.0)
        self._voice_wake_sens.setSingleStep(0.05)
        self._voice_vad = QDoubleSpinBox()
        self._voice_vad.setRange(0.1, 0.95)
        self._voice_vad.setSingleStep(0.05)
        self._voice_timeout = QDoubleSpinBox()
        self._voice_timeout.setRange(2.0, 60.0)
        self._voice_aec = QCheckBox(
            f"Enable Echo Cancellation ({self._lifecycle.platform.audio_aec_backend()})"
        )
        self._voice_gating = QCheckBox("Enable Speech Gating (ignore music/video audio)")
        self._voice_tts_provider = QComboBox()
        self._voice_tts_provider.addItems(["edge_tts", "fish_audio", "os_native"])
        self._voice_tts_voice = QLineEdit()
        self._voice_fish_ref = QLineEdit()
        self._voice_fish_ref.setPlaceholderText("Paste Fish Audio voice ID or https://fish.audio/m/<id> URL")
        self._voice_fish_model = QLineEdit()
        self._voice_fish_model.setPlaceholderText("Optional model header (e.g., s1, speech-1.6, s3-pro-free)")
        self._voice_tts_speed = QDoubleSpinBox()
        self._voice_tts_speed.setRange(0.5, 2.0)
        self._voice_tts_speed.setSingleStep(0.1)
        self._voice_tts_vol = QDoubleSpinBox()
        self._voice_tts_vol.setRange(0.0, 1.0)
        self._voice_tts_vol.setSingleStep(0.05)
        self._voice_resp_len = QComboBox()
        self._voice_resp_len.addItems(["brief", "concise", "detailed"])
        self._voice_spoken = QCheckBox("Speak responses aloud (TTS)")

        form.addRow("Microphone Device ID:", self._voice_mic)
        form.addRow("Recognition Mode:", self._voice_rec_mode)
        form.addRow("Local STT Backend:", self._voice_local_engine)
        form.addRow("Local Model Size:", self._voice_local_model)
        form.addRow("Recognition Language:", self._voice_lang)
        form.addRow("Noise Sensitivity:", self._voice_noise)
        form.addRow("Wake-Word Sensitivity:", self._voice_wake_sens)
        form.addRow("VAD Threshold:", self._voice_vad)
        form.addRow("Speech Timeout (sec):", self._voice_timeout)
        form.addRow("", self._voice_aec)
        form.addRow("", self._voice_gating)
        form.addRow("TTS Provider:", self._voice_tts_provider)
        form.addRow("TTS Voice ID (Edge):", self._voice_tts_voice)
        form.addRow("Fish Audio Voice ID / URL:", self._voice_fish_ref)
        form.addRow("Fish Audio Model:", self._voice_fish_model)
        form.addRow("TTS Speed:", self._voice_tts_speed)
        form.addRow("TTS Volume:", self._voice_tts_vol)
        form.addRow("Response Length:", self._voice_resp_len)
        test_voice_btn = QPushButton("Test Current Voice")
        test_voice_btn.clicked.connect(self._test_voice_preview)
        form.addRow("", self._voice_spoken)
        form.addRow("", test_voice_btn)
        return card

    # 3. AI Providers
    def _build_ai_page(self) -> QWidget:
        card, form = self._make_card_form("AI Providers & Secure API Keys")
        self._ai_primary = QComboBox()
        self._ai_primary.addItems(["groq", "gemini"])
        self._ai_groq_model = QLineEdit()
        self._ai_gemini_model = QLineEdit()
        self._ai_fallback = QCheckBox("Automatic provider fallback when primary fails")
        self._ai_confidence = QDoubleSpinBox()
        self._ai_confidence.setRange(0.1, 0.99)
        self._ai_confidence.setSingleStep(0.05)
        self._ai_timeout = QDoubleSpinBox()
        self._ai_timeout.setRange(5.0, 120.0)

        form.addRow("Primary Intent Provider:", self._ai_primary)
        form.addRow("Groq Model:", self._ai_groq_model)
        form.addRow("Gemini Model:", self._ai_gemini_model)
        form.addRow("Confidence Threshold:", self._ai_confidence)
        form.addRow("API Timeout (sec):", self._ai_timeout)
        form.addRow("", self._ai_fallback)

        key_note = QLabel(
            f"Secrets are stored via OS Keyring ({'available' if self._lifecycle.secrets.keyring_available else 'env/session fallback'})."
        )
        key_note.setObjectName("MutedText")
        form.addRow(key_note)

        for key_name in KNOWN_SECRET_KEYS:
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("Enter new key to update (leave blank to keep existing)")
            status_lbl = QLabel("")
            status_lbl.setObjectName("MutedText")
            clear_btn = QPushButton("Clear")
            clear_btn.setFixedWidth(64)
            clear_btn.clicked.connect(lambda _=False, k=key_name: self._clear_secret(k))

            row_box = QHBoxLayout()
            row_box.addWidget(edit, 1)
            row_box.addWidget(status_lbl)
            row_box.addWidget(clear_btn)
            self._secret_inputs[key_name] = edit
            self._secret_status_labels[key_name] = status_lbl
            form.addRow(f"{key_name}:", row_box)

        return card

    # 4. Computer Control
    def _build_computer_page(self) -> QWidget:
        card, form = self._make_card_form("Computer Control & Safety Confirmations")
        self._comp_uia = QCheckBox("Prefer Accessibility / UI Automation APIs over raw coordinates")
        self._comp_clicks = QCheckBox("Require confirmation before clicking sensitive controls")
        self._comp_typing = QCheckBox("Require confirmation before typing text")
        self._comp_messaging = QCheckBox("Always confirm before typing into messaging apps")
        self._comp_files = QCheckBox("Always confirm before overwriting, moving, or deleting files")
        self._comp_focus_timeout = QDoubleSpinBox()
        self._comp_focus_timeout.setRange(10.0, 600.0)
        self._comp_gesture_port = QLineEdit()
        self._comp_gesture_port.setPlaceholderText("auto (or e.g. COM11)")
        self._comp_gesture_baud = QSpinBox()
        self._comp_gesture_baud.setRange(1200, 115200)
        self._comp_gesture_baud.setSingleStep(1200)

        form.addRow("", self._comp_uia)
        form.addRow("", self._comp_clicks)
        form.addRow("", self._comp_typing)
        form.addRow("", self._comp_messaging)
        form.addRow("", self._comp_files)
        form.addRow("Active App Focus Timeout (sec):", self._comp_focus_timeout)
        form.addRow("Gesture Sensor Port:", self._comp_gesture_port)
        form.addRow("Gesture Baud Rate:", self._comp_gesture_baud)
        return card

    # 5. Applications
    def _build_apps_page(self) -> QWidget:
        card, form = self._make_card_form("Applications & Discovery")
        self._apps_autodiscover = QCheckBox("Automatically discover installed desktop apps")
        self._apps_list = QListWidget()
        self._apps_list.setMinimumHeight(200)
        scan_btn = QPushButton("Scan Installed Applications")
        scan_btn.clicked.connect(self._scan_apps)

        form.addRow("", self._apps_autodiscover)
        form.addRow("Discovery:", scan_btn)
        form.addRow("Detected Apps:", self._apps_list)
        return card

    # 6. Browser
    def _build_browser_page(self) -> QWidget:
        card, form = self._make_card_form("Browser Automation Settings")
        self._br_default = QComboBox()
        self._br_default.addItems(["chrome", "edge", "safari", "default"])
        self._br_search = QComboBox()
        self._br_search.addItems(["google", "duckduckgo", "bing"])
        self._br_headless = QCheckBox("Allow headless browser tasks for background lookups")

        form.addRow("Default Browser:", self._br_default)
        form.addRow("Default Search Engine:", self._br_search)
        form.addRow("", self._br_headless)
        return card

    # 7. Shopping
    def _build_shopping_page(self) -> QWidget:
        card, form = self._make_card_form("Shopping Assistant (India)")
        self._shop_city = QLineEdit()
        self._shop_confirm_cart = QCheckBox("Always ask explicit confirmation before adding to cart (Mandatory)")
        self._shop_amazon = QCheckBox("Enable Amazon India search & comparison")
        self._shop_instamart = QCheckBox("Enable Swiggy Instamart grocery search")
        self._shop_swiggy = QCheckBox("Enable Swiggy food & restaurant search")
        note = QLabel("Final order placement and payments are always restricted to manual user action.")
        note.setObjectName("MutedText")
        note.setWordWrap(True)

        form.addRow("Delivery City:", self._shop_city)
        form.addRow("", self._shop_confirm_cart)
        form.addRow("", self._shop_amazon)
        form.addRow("", self._shop_instamart)
        form.addRow("", self._shop_swiggy)
        form.addRow(note)
        return card

    # 8. Privacy
    def _build_privacy_page(self) -> QWidget:
        card, form = self._make_card_form("Privacy & History Controls")
        self._priv_retain_audio = QCheckBox("Retain raw microphone audio recordings (Off by default)")
        self._priv_conv_history = QCheckBox("Store local conversation history in SQLite")
        self._priv_task_history = QCheckBox("Store task execution history in SQLite")
        self._priv_cloud_notice = QCheckBox("Show indicator before transmitting audio/text to cloud")

        clear_conv_btn = QPushButton("Clear Conversation History")
        clear_conv_btn.clicked.connect(self._clear_conversation_history)
        clear_task_btn = QPushButton("Clear Task History")
        clear_task_btn.clicked.connect(self._clear_task_history)

        btn_row = QHBoxLayout()
        btn_row.addWidget(clear_conv_btn)
        btn_row.addWidget(clear_task_btn)

        form.addRow("", self._priv_retain_audio)
        form.addRow("", self._priv_conv_history)
        form.addRow("", self._priv_task_history)
        form.addRow("", self._priv_cloud_notice)
        form.addRow("Data Cleanup:", btn_row)
        return card

    # 9. Permissions Summary
    def _build_permissions_summary_page(self) -> QWidget:
        card, form = self._make_card_form("Permissions Centre")
        info = QLabel(
            "Manage granular capability approvals (Microphone, Screen Capture, Accessibility, "
            "Keyboard/Mouse, File System, Browser, Shopping, Cloud AI/Speech) and review the Audit Log."
        )
        info.setWordWrap(True)
        open_btn = QPushButton("Open Permissions Centre")
        open_btn.setObjectName("PrimaryButton")
        open_btn.clicked.connect(self.open_permissions_requested.emit)
        form.addRow(info)
        form.addRow("", open_btn)
        return card

    # 10. Advanced
    def _build_advanced_page(self) -> QWidget:
        card, form = self._make_card_form("Advanced Runtime Settings")
        self._adv_log_level = QComboBox()
        self._adv_log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self._adv_retries = QSpinBox()
        self._adv_retries.setRange(0, 5)
        self._adv_compact = QCheckBox("Open floating popup in compact view by default")
        self._adv_ptt_shortcut = QLineEdit()
        data_dir_lbl = QLabel(str(self._lifecycle.data_dir))
        data_dir_lbl.setObjectName("MutedText")

        form.addRow("Log Level:", self._adv_log_level)
        form.addRow("Max Task Step Retries:", self._adv_retries)
        form.addRow("Push-to-Talk Shortcut:", self._adv_ptt_shortcut)
        form.addRow("", self._adv_compact)
        form.addRow("Data Directory:", data_dir_lbl)
        return card

    def _test_voice_preview(self) -> None:
        self.save_to_config()
        tts = self._lifecycle.voice.tts
        if not self._lifecycle.config.voice.spoken_responses:
            self._save_status.setText("Enable 'Speak responses aloud (TTS)' to test voice.")
            return
        if self._lifecycle.config.voice.tts_provider == "fish_audio" and not self._lifecycle.secrets.get_secret("FISH_AUDIO_API_KEY"):
            self._save_status.setText("Fish Audio selected, but FISH_AUDIO_API_KEY is missing (check Settings -> AI Providers).")
            return

        self._save_status.setText("Testing voice...")
        from PySide6.QtWidgets import QApplication

        QApplication.processEvents()
        tts.speak("Hello! This is your configured DEX voice.", block=True)
        if tts.last_error:
            self._save_status.setText(f"Fallback ({tts.last_provider_used}) — Fish Audio error: {tts.last_error}")
        else:
            ref = tts.resolve_fish_reference_id() if tts.last_provider_used == "fish_audio" else tts.select_voice()
            self._save_status.setText(f"Played via {tts.last_provider_used} ({ref or 'default'}).")

    def _scan_apps(self) -> None:
        self._apps_list.clear()
        apps = self._lifecycle.platform.discover_installed_apps()
        if not apps:
            self._apps_list.addItem("No installed applications detected in standard locations.")
            return
        for app in apps[:80]:
            self._apps_list.addItem(f"{app.name}  [{app.source}] — {app.executable}")

    def _clear_secret(self, key_name: str) -> None:
        self._lifecycle.secrets.delete_secret(key_name)
        self._secret_inputs[key_name].clear()
        self._refresh_secret_labels()
        self._save_status.setText(f"Cleared {key_name}.")
        self.settings_saved.emit()

    def _refresh_secret_labels(self) -> None:
        for key_name, lbl in self._secret_status_labels.items():
            status = self._lifecycle.secrets.get_status(key_name)
            if status.configured:
                lbl.setText(f"Configured ({status.source}: {status.masked_preview})")
            else:
                lbl.setText("Not set")

    def _clear_conversation_history(self) -> None:
        self._lifecycle.db.clear_conversation_history()
        self._lifecycle.audit.record("history_cleared", "user", "conversation_messages", "allowed")
        self._save_status.setText("Conversation history cleared.")
        self.history_cleared.emit()

    def _clear_task_history(self) -> None:
        self._lifecycle.db.clear_task_history()
        self._lifecycle.audit.record("history_cleared", "user", "task_history", "allowed")
        self._save_status.setText("Task history cleared.")
        self.history_cleared.emit()

    def load_from_config(self) -> None:
        cfg = self._lifecycle.config
        self._gen_language.setCurrentText(cfg.general.language)
        self._gen_mode.setCurrentText(cfg.general.interaction_mode)
        self._gen_startup.setChecked(cfg.general.launch_on_startup)
        self._gen_timeout.setValue(cfg.general.overlay_timeout_sec)
        self._gen_dry_run.setChecked(cfg.general.dry_run_mode)

        self._voice_mic.setText(cfg.voice.microphone_id)
        self._voice_rec_mode.setCurrentText(cfg.voice.recognition_mode)
        self._voice_local_engine.setCurrentText(cfg.voice.local_engine)
        self._voice_local_model.setCurrentText(cfg.voice.local_model)
        self._voice_lang.setCurrentText(cfg.voice.recognition_language)
        self._voice_noise.setValue(cfg.voice.noise_sensitivity)
        self._voice_wake_sens.setValue(cfg.voice.wake_word_sensitivity)
        self._voice_vad.setValue(cfg.voice.vad_threshold)
        self._voice_timeout.setValue(cfg.voice.speech_timeout_sec)
        self._voice_aec.setChecked(cfg.voice.echo_cancellation)
        self._voice_gating.setChecked(cfg.voice.speech_gating)
        self._voice_tts_provider.setCurrentText(cfg.voice.tts_provider)
        self._voice_tts_voice.setText(cfg.voice.tts_voice)
        self._voice_fish_ref.setText(cfg.voice.fish_audio_reference_id)
        self._voice_fish_model.setText(cfg.voice.fish_audio_model)
        self._voice_tts_speed.setValue(cfg.voice.tts_speed)
        self._voice_tts_vol.setValue(cfg.voice.tts_volume)
        self._voice_resp_len.setCurrentText(cfg.voice.response_length)
        self._voice_spoken.setChecked(cfg.voice.spoken_responses)

        self._ai_primary.setCurrentText(cfg.ai.primary_provider)
        self._ai_groq_model.setText(cfg.ai.groq_model)
        self._ai_gemini_model.setText(cfg.ai.gemini_model)
        self._ai_fallback.setChecked(cfg.ai.fallback_enabled)
        self._ai_confidence.setValue(cfg.ai.confidence_threshold)
        self._ai_timeout.setValue(cfg.ai.request_timeout_sec)
        self._refresh_secret_labels()

        self._comp_uia.setChecked(cfg.computer.prefer_accessibility_api)
        self._comp_clicks.setChecked(cfg.computer.confirm_clicks)
        self._comp_typing.setChecked(cfg.computer.confirm_typing)
        self._comp_messaging.setChecked(cfg.computer.confirm_messaging_apps)
        self._comp_files.setChecked(cfg.computer.confirm_file_destructive)
        self._comp_focus_timeout.setValue(cfg.computer.app_focus_timeout_sec)
        self._comp_gesture_port.setText(cfg.computer.gesture_port)
        self._comp_gesture_baud.setValue(cfg.computer.gesture_baud)

        self._apps_autodiscover.setChecked(cfg.applications.auto_discover_apps)

        self._br_default.setCurrentText(cfg.browser.default_browser)
        self._br_search.setCurrentText(cfg.browser.search_engine)
        self._br_headless.setChecked(cfg.browser.headless_automation)

        self._shop_city.setText(cfg.shopping.preferred_city)
        self._shop_confirm_cart.setChecked(cfg.shopping.confirm_add_to_cart)
        self._shop_amazon.setChecked(cfg.shopping.allow_amazon)
        self._shop_instamart.setChecked(cfg.shopping.allow_instamart)
        self._shop_swiggy.setChecked(cfg.shopping.allow_swiggy)

        self._priv_retain_audio.setChecked(cfg.privacy.retain_audio_recordings)
        self._priv_conv_history.setChecked(cfg.privacy.store_conversation_history)
        self._priv_task_history.setChecked(cfg.privacy.store_task_history)
        self._priv_cloud_notice.setChecked(cfg.privacy.cloud_transmission_notice)

        self._adv_log_level.setCurrentText(cfg.advanced.log_level)
        self._adv_retries.setValue(cfg.advanced.max_task_retries)
        self._adv_compact.setChecked(cfg.advanced.overlay_compact_default)
        self._adv_ptt_shortcut.setText(cfg.advanced.push_to_talk_shortcut)

    def save_to_config(self) -> None:
        cfg: DexConfig = self._lifecycle.config
        cfg.general.language = self._gen_language.currentText()
        cfg.general.interaction_mode = self._gen_mode.currentText()
        cfg.general.launch_on_startup = self._gen_startup.isChecked()
        cfg.general.overlay_timeout_sec = self._gen_timeout.value()
        cfg.general.dry_run_mode = self._gen_dry_run.isChecked()

        cfg.voice.microphone_id = self._voice_mic.text().strip() or "default"
        cfg.voice.recognition_mode = self._voice_rec_mode.currentText()
        cfg.voice.local_engine = self._voice_local_engine.currentText()
        cfg.voice.local_model = self._voice_local_model.currentText()
        cfg.voice.recognition_language = self._voice_lang.currentText()
        cfg.voice.noise_sensitivity = self._voice_noise.value()
        cfg.voice.wake_word_sensitivity = self._voice_wake_sens.value()
        cfg.voice.vad_threshold = self._voice_vad.value()
        cfg.voice.speech_timeout_sec = self._voice_timeout.value()
        cfg.voice.echo_cancellation = self._voice_aec.isChecked()
        cfg.voice.speech_gating = self._voice_gating.isChecked()
        cfg.voice.tts_provider = self._voice_tts_provider.currentText()
        cfg.voice.tts_voice = self._voice_tts_voice.text().strip() or "en-IN-NeerjaNeural"
        cfg.voice.fish_audio_reference_id = self._voice_fish_ref.text().strip()
        cfg.voice.fish_audio_model = self._voice_fish_model.text().strip()
        cfg.voice.tts_speed = self._voice_tts_speed.value()
        cfg.voice.tts_volume = self._voice_tts_vol.value()
        cfg.voice.response_length = self._voice_resp_len.currentText()
        cfg.voice.spoken_responses = self._voice_spoken.isChecked()

        cfg.ai.primary_provider = self._ai_primary.currentText()
        cfg.ai.groq_model = self._ai_groq_model.text().strip() or "openai/gpt-oss-20b"
        cfg.ai.gemini_model = self._ai_gemini_model.text().strip() or "gemini-2.5-flash"
        cfg.ai.fallback_enabled = self._ai_fallback.isChecked()
        cfg.ai.confidence_threshold = self._ai_confidence.value()
        cfg.ai.request_timeout_sec = self._ai_timeout.value()

        cfg.computer.prefer_accessibility_api = self._comp_uia.isChecked()
        cfg.computer.confirm_clicks = self._comp_clicks.isChecked()
        cfg.computer.confirm_typing = self._comp_typing.isChecked()
        cfg.computer.confirm_messaging_apps = self._comp_messaging.isChecked()
        cfg.computer.confirm_file_destructive = self._comp_files.isChecked()
        cfg.computer.app_focus_timeout_sec = self._comp_focus_timeout.value()
        cfg.computer.gesture_port = self._comp_gesture_port.text().strip() or "auto"
        cfg.computer.gesture_baud = self._comp_gesture_baud.value()

        cfg.applications.auto_discover_apps = self._apps_autodiscover.isChecked()

        cfg.browser.default_browser = self._br_default.currentText()
        cfg.browser.search_engine = self._br_search.currentText()
        cfg.browser.headless_automation = self._br_headless.isChecked()

        cfg.shopping.preferred_city = self._shop_city.text().strip() or "Bengaluru"
        cfg.shopping.confirm_add_to_cart = self._shop_confirm_cart.isChecked()
        cfg.shopping.allow_amazon = self._shop_amazon.isChecked()
        cfg.shopping.allow_instamart = self._shop_instamart.isChecked()
        cfg.shopping.allow_swiggy = self._shop_swiggy.isChecked()

        cfg.privacy.retain_audio_recordings = self._priv_retain_audio.isChecked()
        cfg.privacy.store_conversation_history = self._priv_conv_history.isChecked()
        cfg.privacy.store_task_history = self._priv_task_history.isChecked()
        cfg.privacy.cloud_transmission_notice = self._priv_cloud_notice.isChecked()

        cfg.advanced.log_level = self._adv_log_level.currentText()
        cfg.advanced.max_task_retries = self._adv_retries.value()
        cfg.advanced.overlay_compact_default = self._adv_compact.isChecked()
        cfg.advanced.push_to_talk_shortcut = self._adv_ptt_shortcut.text().strip() or "Ctrl+Shift+Space"

        for key_name, edit in self._secret_inputs.items():
            val = edit.text().strip()
            if val:
                self._lifecycle.secrets.set_secret(key_name, val)
                edit.clear()

        self._lifecycle.config_manager.save(cfg)
        self._refresh_secret_labels()
        self._save_status.setText("Settings saved.")
        self.settings_saved.emit()

    def _reset_defaults(self) -> None:
        reply = QMessageBox.question(
            self,
            "Reset Settings",
            "Reset all DEX settings to default values? (API keys are preserved.)",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._lifecycle.config_manager.reset_defaults()
            self.load_from_config()
            self._save_status.setText("Defaults restored.")
            self.settings_saved.emit()
