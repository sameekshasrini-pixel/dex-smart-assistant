"""End-to-end voice interaction pipeline supporting all 5 modes and deduplication."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from dex.app.configuration import DexConfig
from dex.platforms.base import PlatformAdapter
from dex.security.permissions import PermissionManager
from dex.security.secrets import SecretManager
from dex.voice.audio_processing import EchoCanceller, SpeechGatingFilter
from dex.voice.microphone import MicrophoneManager, compute_rms
from dex.voice.speech_output import SoundFeedback, SpeechOutputManager
from dex.voice.transcription import HybridTranscriber, TranscriptionResult
from dex.voice.vad import SileroVAD, SpeechEndpointDetector
from dex.voice.wake_word import WakeWordDetector

logger = logging.getLogger("dex.voice.pipeline")


class VoicePipeline:
    """Coordinates mic -> AEC/gating -> VAD -> wake word -> STT -> command dispatch -> TTS."""

    def __init__(
        self,
        config: DexConfig,
        platform: PlatformAdapter,
        secrets: SecretManager,
        permissions: PermissionManager,
        on_state: Callable[[str, str, str], None] | None = None,
        on_command: Callable[[TranscriptionResult], None] | None = None,
        on_audio_level: Callable[[float], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._config = config
        self._platform = platform
        self._permissions = permissions
        self._on_state = on_state
        self._on_command = on_command
        self._on_audio_level = on_audio_level
        self._on_error = on_error

        self.microphone = MicrophoneManager()
        self.echo_canceller = EchoCanceller(
            backend_name=platform.audio_aec_backend(),
            enabled=config.voice.echo_cancellation,
        )
        self.speech_gate = SpeechGatingFilter(
            enabled=config.voice.speech_gating,
            noise_sensitivity=config.voice.noise_sensitivity,
        )
        self.vad = SileroVAD(
            threshold=config.voice.vad_threshold,
            noise_floor_rms=self.microphone.noise_floor_rms,
        )
        self.endpoint = SpeechEndpointDetector(
            vad=self.vad,
            max_utterance_sec=config.voice.speech_timeout_sec,
        )
        self.wake_word = WakeWordDetector(sensitivity=config.voice.wake_word_sensitivity)
        self.transcriber = HybridTranscriber(config=config, secrets=secrets, permissions=permissions)
        self.sounds = SoundFeedback(enabled=True)
        self.tts = SpeechOutputManager(config=config, secrets=secrets, echo_canceller=self.echo_canceller)

        self._running = False
        self._worker: threading.Thread | None = None
        self._ptt_active = False
        self._ptt_buffer: list[list[float]] = []
        self._awake_until = 0.0
        self._last_dispatched_text = ""
        self._last_dispatched_ts = 0.0
        self._calib_samples: list[list[float]] = []
        self._needs_live_calibration = False
        self._vad_dispatch_lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running

    def refresh_settings(self) -> None:
        """Apply updated voice settings without forced mic recalibration."""
        self.microphone.select_device(self._config.voice.microphone_id)
        self.echo_canceller.enabled = self._config.voice.echo_cancellation
        self.speech_gate.enabled = self._config.voice.speech_gating
        self.speech_gate.noise_sensitivity = self._config.voice.noise_sensitivity
        self.vad.threshold = self._config.voice.vad_threshold
        self.wake_word.set_sensitivity(self._config.voice.wake_word_sensitivity)

    def start(self) -> tuple[bool, str]:
        if self._permissions.get_state("microphone") == "denied":
            msg = "Microphone permission is denied in Permissions Centre."
            if self._on_error:
                self._on_error(msg)
            return False, msg

        self.refresh_settings()
        ok, msg = self.microphone.start_capture(level_callback=self._on_audio_level)
        if not ok:
            if self._on_error:
                self._on_error(msg)
            return False, msg

        self.vad.noise_floor_rms = self.microphone.noise_floor_rms
        self._needs_live_calibration = not self.microphone.is_calibrated
        self._calib_samples.clear()
        self._running = True
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, name="dex-voice-pipeline", daemon=True)
            self._worker.start()
        return True, msg

    def stop(self) -> None:
        self._running = False
        self._ptt_active = False
        self.endpoint.reset()
        self.microphone.stop_capture()
        if self._worker is not None and self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=0.5)

    def begin_push_to_talk(self) -> None:
        """Start capturing a direct command for push-to-talk or hold-to-talk."""
        self.microphone.clear_frames()
        self._ptt_buffer.clear()
        self.endpoint.reset()
        self._awake_until = 0.0
        self._ptt_active = True
        self.sounds.play("listening")
        self._emit_state("listening", "Listening...", "Hold to talk active")

    def end_push_to_talk(self) -> None:
        if not self._ptt_active:
            return
        self._ptt_active = False
        self._awake_until = 0.0
        trailing = self.microphone.drain_frames()
        frames = list(self._ptt_buffer) + trailing
        self._ptt_buffer.clear()
        self.endpoint.reset()

        min_rms = max(0.004, self.microphone.noise_floor_rms * 0.85)
        has_speech_energy = any(compute_rms(f) >= min_rms for f in frames)
        if len(frames) >= 4 and has_speech_energy:
            threading.Thread(
                target=self.process_utterance,
                args=(frames,),
                kwargs={"direct_command": True},
                name="dex-ptt-dispatch",
                daemon=True,
            ).start()
        else:
            self._emit_state("idle", "No speech captured.", "Hold the button while speaking")

    def process_utterance(
        self,
        frames: list[list[float]],
        mock_transcript: str | None = None,
        direct_command: bool = False,
    ) -> TranscriptionResult | None:
        """Process a captured utterance (wake-word check + transcription + deduplicated dispatch)."""
        mode = self._config.general.interaction_mode
        if mode == "text" and not direct_command:
            return None

        self._emit_state("transcribing", "Transcribing...", f"Mode: {mode}")
        result = self.transcriber.transcribe(
            frames,
            sample_rate=self.microphone.sample_rate,
            partial_callback=lambda partial: self._emit_state("transcribing", partial, "Live transcription"),
            mock_transcript=mock_transcript,
        )
        if not result.text:
            if result.error and self._on_error:
                self._on_error(result.error)
            else:
                self._emit_state("idle", "Ready.", "No speech recognized")
            return result

        logger.info("Voice transcribed (%s, %s): %s", result.backend, result.language, result.text)
        command_text = result.text
        if mode == "wake_word" and not direct_command and not self._ptt_active and time.monotonic() > self._awake_until:
            wake = self.wake_word.match_transcript(result.text)
            if not wake.detected:
                self._emit_state("idle", "Ready.", "Say 'Hey DEX' before your command")
                return None
            self.sounds.play("wake")
            self._emit_state("wake_detected", "Hey DEX!", f"Matched '{wake.matched_phrase}'")
            if not wake.remainder_command:
                self._awake_until = time.monotonic() + self._config.voice.speech_timeout_sec
                self.sounds.play("listening")
                self._emit_state("listening", "Listening for command...", "Say your instruction")
                return result
            command_text = wake.remainder_command

        # Deduplicate rapid duplicate transcriptions within 1.5s
        now = time.monotonic()
        norm_cmd = command_text.strip().lower()
        if norm_cmd == self._last_dispatched_text and (now - self._last_dispatched_ts) < 1.5:
            logger.debug("Ignored duplicate voice command: %s", command_text)
            return result

        self._last_dispatched_text = norm_cmd
        self._last_dispatched_ts = now
        self._awake_until = 0.0

        self._emit_state("thinking", command_text, "Understanding command...")
        final_result = TranscriptionResult(
            text=command_text,
            language=result.language,
            confidence=result.confidence,
            backend=result.backend,
        )
        if self._on_command:
            self._on_command(final_result)
        return final_result

    def _emit_state(self, state: str, transcript: str, detail: str) -> None:
        if self._on_state:
            try:
                self._on_state(state, transcript, detail)
            except Exception:
                pass

    def _loop(self) -> None:
        while self._running:
            frame = self.microphone.read_frame(timeout_sec=0.1)
            if frame is None:
                continue
            try:
                if self._ptt_active:
                    self._ptt_buffer.append(frame)
                    continue

                if self._needs_live_calibration:
                    if compute_rms(frame) < 0.05:
                        self._calib_samples.append(frame)
                        if len(self._calib_samples) >= 8:
                            self.microphone.calibrate_noise_floor(self._calib_samples)
                            self.vad.noise_floor_rms = self.microphone.noise_floor_rms
                            self._calib_samples.clear()
                            self._needs_live_calibration = False
                        continue
                    self._needs_live_calibration = False

                if self._config.general.interaction_mode in ("push_to_talk", "hold_to_talk"):
                    self.endpoint.reset()
                    continue

                decision = self.speech_gate.evaluate(
                    frame,
                    noise_floor_rms=self.microphone.noise_floor_rms,
                    echo_canceller=self.echo_canceller,
                )
                if decision.reason == "self_echo_suppressed":
                    self.endpoint.reset()
                    continue

                event = self.endpoint.process_frame(
                    decision.cleaned_samples,
                    force_silence=not decision.allow_frame,
                )
                if event.started:
                    logger.debug("Voice speech started (mode=%s)", self._config.general.interaction_mode)
                    if self._config.general.interaction_mode == "always_listening" or (
                        time.monotonic() <= self._awake_until
                    ):
                        self._emit_state("listening", "Listening...", "Speech detected")
                if event.ended and event.utterance_frames:
                    logger.debug("Voice speech ended (%d frames)", len(event.utterance_frames))
                    utterance = list(event.utterance_frames)
                    if self._vad_dispatch_lock.acquire(blocking=False):
                        def _dispatch_vad(buf: list[list[float]] = utterance) -> None:
                            try:
                                if not self._ptt_active:
                                    self.process_utterance(buf)
                            finally:
                                self._vad_dispatch_lock.release()

                        threading.Thread(target=_dispatch_vad, name="dex-vad-dispatch", daemon=True).start()
            except Exception as exc:
                logger.exception("Voice pipeline recovered from frame error: %s", exc)
                if self._on_error:
                    self._on_error(f"Voice processing error: {exc}")
