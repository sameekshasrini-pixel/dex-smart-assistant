"""Echo cancellation and speech gating (adapted from computer-use voice pipeline principles)."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from dex.voice.microphone import compute_rms


@dataclass(frozen=True, slots=True)
class AudioGateDecision:
    """Output of speech gating & echo cancellation for an incoming microphone frame."""

    allow_frame: bool
    cleaned_samples: list[float]
    reason: str
    rms: float


class EchoCanceller:
    """Cross-platform adaptive echo suppressor preventing DEX from hearing its own TTS output."""

    def __init__(self, backend_name: str = "generic", enabled: bool = True, echo_tail_sec: float = 0.45) -> None:
        self.backend_name = backend_name
        self.enabled = enabled
        self.echo_tail_sec = echo_tail_sec
        self._tts_active: bool = False
        self._last_tts_end_ts: float = 0.0
        self._reference_rms_history: deque[float] = deque(maxlen=32)

    def notify_playback_started(self) -> None:
        self._tts_active = True

    def notify_playback_stopped(self) -> None:
        self._tts_active = False
        self._last_tts_end_ts = time.monotonic()

    def push_reference_frame(self, samples: list[float]) -> None:
        self._reference_rms_history.append(compute_rms(samples))

    @property
    def is_playback_or_tail_active(self) -> bool:
        if self._tts_active:
            return True
        return (time.monotonic() - self._last_tts_end_ts) < self.echo_tail_sec

    def process_frame(self, mic_samples: list[float], ref_samples: list[float] | None = None) -> tuple[list[float], bool]:
        """Return echo-attenuated samples and whether the frame is likely self-echo."""
        if not self.enabled or not mic_samples:
            return mic_samples, False

        if ref_samples and len(ref_samples) == len(mic_samples):
            # Simple normalized residual subtraction
            mic_energy = sum(x * x for x in mic_samples)
            ref_energy = sum(r * r for r in ref_samples)
            if ref_energy > 1e-6:
                corr = sum(m * r for m, r in zip(mic_samples, ref_samples)) / ref_energy
                gain = max(0.0, min(1.5, corr))
                cleaned = [m - gain * r for m, r in zip(mic_samples, ref_samples)]
                residual_ratio = sum(c * c for c in cleaned) / max(mic_energy, 1e-8)
                if residual_ratio < 0.25:
                    return cleaned, True
                return cleaned, False

        if self.is_playback_or_tail_active:
            mic_rms = compute_rms(mic_samples)
            ref_rms = max(self._reference_rms_history) if self._reference_rms_history else 0.15
            # Allow barge-in only if user voice clearly exceeds TTS playback level
            if mic_rms < max(0.18, ref_rms * 1.4):
                return [s * 0.05 for s in mic_samples], True

        return mic_samples, False


class SpeechGatingFilter:
    """Separates human speech commands from continuous background music/video/noise."""

    def __init__(self, enabled: bool = True, noise_sensitivity: float = 0.5) -> None:
        self.enabled = enabled
        self.noise_sensitivity = max(0.0, min(1.0, noise_sensitivity))
        self._external_media_playing: bool = False
        self._steady_frames: int = 0
        self._rms_history: deque[float] = deque(maxlen=25)

    def set_external_media_playing(self, playing: bool) -> None:
        self._external_media_playing = playing

    def evaluate(
        self,
        samples: list[float],
        noise_floor_rms: float,
        echo_canceller: EchoCanceller | None = None,
    ) -> AudioGateDecision:
        cleaned = samples
        if echo_canceller is not None:
            cleaned, is_echo = echo_canceller.process_frame(samples)
            if is_echo:
                return AudioGateDecision(
                    allow_frame=False,
                    cleaned_samples=cleaned,
                    reason="self_echo_suppressed",
                    rms=compute_rms(cleaned),
                )

        rms = compute_rms(cleaned)
        if not self.enabled:
            return AudioGateDecision(allow_frame=True, cleaned_samples=cleaned, reason="gating_disabled", rms=rms)

        min_gate = noise_floor_rms * (1.2 + (1.0 - self.noise_sensitivity) * 1.6)
        if rms < min_gate:
            self._steady_frames = 0
            return AudioGateDecision(allow_frame=False, cleaned_samples=cleaned, reason="below_noise_gate", rms=rms)

        # Continuous flat-envelope audio (like steady music/fan) lacks syllabic modulation.
        self._rms_history.append(rms)
        if len(self._rms_history) >= 15:
            mean_rms = sum(self._rms_history) / len(self._rms_history)
            variance = sum((x - mean_rms) ** 2 for x in self._rms_history) / len(self._rms_history)
            coeff_var = (variance ** 0.5) / max(mean_rms, 1e-6)
            if coeff_var < 0.04 and self._external_media_playing:
                return AudioGateDecision(
                    allow_frame=False,
                    cleaned_samples=cleaned,
                    reason="background_media_gated",
                    rms=rms,
                )

        return AudioGateDecision(allow_frame=True, cleaned_samples=cleaned, reason="human_speech_candidate", rms=rms)
