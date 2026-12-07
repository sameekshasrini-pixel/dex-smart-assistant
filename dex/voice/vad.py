"""Voice Activity Detection (Silero VAD adapter + cross-platform fallback) and endpointing."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from dex.voice.microphone import compute_rms

logger = logging.getLogger("dex.voice.vad")


def _zero_crossing_rate(samples: list[float]) -> float:
    if len(samples) < 2:
        return 0.0
    crossings = 0
    prev_pos = samples[0] >= 0.0
    for val in samples[1:]:
        cur_pos = val >= 0.0
        if cur_pos != prev_pos:
            crossings += 1
        prev_pos = cur_pos
    return crossings / (len(samples) - 1)


class SileroVAD:
    """Uses `silero_vad` when installed, with a calibrated acoustic speech-probability fallback."""

    def __init__(self, threshold: float = 0.5, noise_floor_rms: float = 0.012, sample_rate: int = 16000) -> None:
        self.threshold = max(0.05, min(0.95, threshold))
        self.noise_floor_rms = max(0.002, noise_floor_rms)
        self.sample_rate = sample_rate
        self._silero_model: object | None = None
        self._try_load_silero()

    def _try_load_silero(self) -> None:
        try:
            from silero_vad import load_silero_vad  # type: ignore[import-not-found]

            self._silero_model = load_silero_vad()
            logger.info("Loaded Silero VAD model.")
        except Exception:
            self._silero_model = None

    @property
    def backend_name(self) -> str:
        return "silero_vad" if self._silero_model is not None else "calibrated_acoustic_vad"

    def speech_probability(self, samples: list[float]) -> float:
        """Return speech probability in [0.0, 1.0] for a single audio frame."""
        if not samples:
            return 0.0

        if self._silero_model is not None:
            try:
                import torch  # type: ignore[import-not-found]

                tensor = torch.tensor(samples, dtype=torch.float32)
                prob = float(self._silero_model(tensor, self.sample_rate).item())  # type: ignore[operator]
                return max(0.0, min(1.0, prob))
            except Exception as exc:
                logger.debug("Silero VAD inference failed, falling back: %s", exc)
                self._silero_model = None

        rms = compute_rms(samples)
        zcr = _zero_crossing_rate(samples)
        snr = rms / max(self.noise_floor_rms, 0.002)

        # Typical human voiced speech at 16 kHz exhibits moderate ZCR (0.02 - 0.38).
        zcr_factor = 1.0 if 0.01 <= zcr <= 0.42 else 0.35
        if snr <= 1.2:
            return min(0.25, snr * 0.15)
        raw = min(1.0, ((snr - 1.0) / 4.0) * zcr_factor)
        return max(0.0, min(1.0, raw))

    def is_speech(self, samples: list[float]) -> bool:
        return self.speech_probability(samples) >= self.threshold


@dataclass
class EndpointEvent:
    """Result emitted by SpeechEndpointDetector for each incoming frame."""

    speech_active: bool
    started: bool = False
    ended: bool = False
    timed_out: bool = False
    utterance_frames: list[list[float]] | None = None


class SpeechEndpointDetector:
    """Segments spoken utterances using VAD + trailing silence & max duration timeout."""

    def __init__(
        self,
        vad: SileroVAD,
        frame_ms: int = 30,
        min_speech_ms: int = 120,
        end_silence_ms: int = 750,
        max_utterance_sec: float = 10.0,
    ) -> None:
        self._vad = vad
        self._frame_ms = frame_ms
        self._min_speech_frames = max(1, min_speech_ms // frame_ms)
        self._end_silence_frames = max(2, end_silence_ms // frame_ms)
        self._max_frames = max(10, int((max_utterance_sec * 1000) / frame_ms))

        self._active = False
        self._speech_streak = 0
        self._silence_streak = 0
        self._started_at = 0.0
        self._buffer: list[list[float]] = []

    def reset(self) -> None:
        self._active = False
        self._speech_streak = 0
        self._silence_streak = 0
        self._started_at = 0.0
        self._buffer.clear()

    def flush(self) -> list[list[float]] | None:
        """Return buffered speech frames immediately (used on Push-to-Talk release)."""
        if len(self._buffer) < self._min_speech_frames:
            self.reset()
            return None
        frames = list(self._buffer)
        self.reset()
        return frames

    def process_frame(self, samples: list[float], force_silence: bool = False) -> EndpointEvent:
        is_speech = False if force_silence else self._vad.is_speech(samples)

        if not self._active:
            if is_speech:
                self._speech_streak += 1
                self._buffer.append(samples)
                if self._speech_streak >= self._min_speech_frames:
                    self._active = True
                    self._silence_streak = 0
                    self._started_at = time.monotonic()
                    return EndpointEvent(speech_active=True, started=True)
            else:
                self._speech_streak = 0
                self._buffer.clear()
            return EndpointEvent(speech_active=False)

        # Currently inside active speech segment
        self._buffer.append(samples)
        if is_speech:
            self._silence_streak = 0
        else:
            self._silence_streak += 1

        max_sec = (self._max_frames * self._frame_ms) / 1000.0
        elapsed_exceeded = self._started_at > 0.0 and (time.monotonic() - self._started_at) >= max_sec
        if len(self._buffer) >= self._max_frames or elapsed_exceeded:
            frames = list(self._buffer)
            self.reset()
            return EndpointEvent(speech_active=False, ended=True, timed_out=True, utterance_frames=frames)

        if self._silence_streak >= self._end_silence_frames:
            frames = list(self._buffer)
            self.reset()
            return EndpointEvent(speech_active=False, ended=True, utterance_frames=frames)

        return EndpointEvent(speech_active=True)
