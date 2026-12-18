"""Cross-platform microphone enumeration, calibration, and PCM frame capture."""

from __future__ import annotations

import array
import logging
import math
import queue
import threading
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger("dex.voice.microphone")

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_FRAME_MS = 30
DEFAULT_FRAME_SAMPLES = int(DEFAULT_SAMPLE_RATE * DEFAULT_FRAME_MS / 1000)


@dataclass(frozen=True, slots=True)
class AudioDevice:
    """Represents an audio input device."""

    id: str
    name: str
    is_default: bool = False
    sample_rate: int = DEFAULT_SAMPLE_RATE
    channels: int = 1


def pcm16_bytes_to_floats(pcm_bytes: bytes) -> list[float]:
    """Convert little-endian signed 16-bit PCM bytes into normalized [-1.0, 1.0] floats."""
    if not pcm_bytes:
        return []
    samples = array.array("h")
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples.frombytes(pcm_bytes[:usable])
    return [s / 32768.0 for s in samples]


def floats_to_pcm16_bytes(samples: list[float]) -> bytes:
    """Convert normalized [-1.0, 1.0] floats into little-endian signed 16-bit PCM bytes."""
    clipped = [max(-32768, min(32767, int(round(s * 32767.0)))) for s in samples]
    arr = array.array("h", clipped)
    return arr.tobytes()


def compute_rms(samples: list[float] | bytes) -> float:
    """Compute normalized RMS amplitude in [0.0, 1.0] for float or PCM16 samples."""
    if isinstance(samples, (bytes, bytearray)):
        float_samples = pcm16_bytes_to_floats(bytes(samples))
    else:
        float_samples = samples
    if not float_samples:
        return 0.0
    mean_sq = sum(s * s for s in float_samples) / len(float_samples)
    return min(1.0, math.sqrt(mean_sq))


def resample_linear(samples: list[float], src_rate: int, dst_rate: int) -> list[float]:
    """Lightweight linear resampler when hardware mic rate differs from 16 kHz."""
    if not samples or src_rate == dst_rate or src_rate <= 0 or dst_rate <= 0:
        return samples
    out_len = max(1, int(round(len(samples) * dst_rate / src_rate)))
    if out_len == len(samples):
        return samples
    scale = (len(samples) - 1) / max(1, out_len - 1)
    result: list[float] = []
    max_idx = len(samples) - 1
    for i in range(out_len):
        pos = i * scale
        lo = int(pos)
        hi = min(max_idx, lo + 1)
        frac = pos - lo
        result.append(samples[lo] * (1.0 - frac) + samples[hi] * frac)
    return result


class MicrophoneManager:
    """Discovers microphones, calibrates ambient noise once, and streams 16 kHz mono frames."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE, frame_ms: int = DEFAULT_FRAME_MS) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_samples = int(sample_rate * frame_ms / 1000)
        self.selected_device_id: str = "default"
        self.noise_floor_rms: float = 0.006
        self._calibrated: bool = False
        self._running: bool = False
        self._frame_queue: queue.Queue[list[float]] = queue.Queue(maxsize=256)
        self._stream: object | None = None
        self._qt_source: object | None = None
        self._qt_io: object | None = None
        self._lock = threading.Lock()
        self._level_callback: Callable[[float], None] | None = None

    @property
    def is_calibrated(self) -> bool:
        return self._calibrated

    @property
    def is_capturing(self) -> bool:
        return self._running

    def list_devices(self) -> list[AudioDevice]:
        """Enumerate available microphone input devices across Windows and macOS."""
        devices: list[AudioDevice] = []
        try:
            import sounddevice as sd

            default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else None
            for idx, info in enumerate(sd.query_devices()):
                if info.get("max_input_channels", 0) > 0:
                    devices.append(
                        AudioDevice(
                            id=str(idx),
                            name=str(info.get("name", f"Microphone {idx}")),
                            is_default=(idx == default_in),
                            sample_rate=int(info.get("default_samplerate", self.sample_rate)),
                            channels=1,
                        )
                    )
            if devices:
                return devices
        except Exception as exc:
            logger.debug("sounddevice enumeration skipped: %s", exc)

        try:
            from PySide6.QtMultimedia import QMediaDevices

            default_dev = QMediaDevices.defaultAudioInput()
            for dev in QMediaDevices.audioInputs():
                dev_id = bytes(dev.id()).decode("utf-8", errors="ignore") or dev.description()
                devices.append(
                    AudioDevice(
                        id=dev_id,
                        name=dev.description(),
                        is_default=(dev.id() == default_dev.id()),
                        sample_rate=self.sample_rate,
                        channels=1,
                    )
                )
            if devices:
                return devices
        except Exception as exc:
            logger.debug("QtMultimedia enumeration skipped: %s", exc)

        return [AudioDevice(id="default", name="System Default Microphone", is_default=True)]

    def select_device(self, device_id: str) -> None:
        self.selected_device_id = device_id or "default"

    def calibrate_noise_floor(self, frames: list[list[float]] | None = None) -> float:
        """Calibrate ambient noise floor once per session (or on explicit recalibration)."""
        if frames:
            rms_values = [compute_rms(frame) for frame in frames if frame]
            if rms_values:
                avg = sum(rms_values) / len(rms_values)
                self.noise_floor_rms = max(0.003, min(0.25, avg * 1.35))
        else:
            # Measure briefly if stream is active, otherwise keep conservative default
            sampled: list[float] = []
            while not self._frame_queue.empty() and len(sampled) < 10:
                try:
                    sampled.append(compute_rms(self._frame_queue.get_nowait()))
                except queue.Empty:
                    break
            if sampled:
                self.noise_floor_rms = max(0.003, min(0.25, (sum(sampled) / len(sampled)) * 1.35))
                self._calibrated = True
            return self.noise_floor_rms
        self._calibrated = True
        return self.noise_floor_rms

    def push_frame(self, samples: list[float]) -> None:
        """Inject an audio frame (used by live capture backends and deterministic tests)."""
        if self._level_callback is not None:
            try:
                self._level_callback(compute_rms(samples))
            except Exception:
                pass
        try:
            self._frame_queue.put_nowait(samples)
        except queue.Full:
            try:
                self._frame_queue.get_nowait()
                self._frame_queue.put_nowait(samples)
            except queue.Empty:
                pass

    def read_frame(self, timeout_sec: float = 0.1) -> list[float] | None:
        try:
            return self._frame_queue.get(timeout=timeout_sec)
        except queue.Empty:
            return None

    def drain_frames(self) -> list[list[float]]:
        """Pop and return all currently buffered frames without blocking."""
        drained: list[list[float]] = []
        while True:
            try:
                drained.append(self._frame_queue.get_nowait())
            except queue.Empty:
                break
        return drained

    def clear_frames(self) -> None:
        """Discard any stale buffered audio frames from previous capture."""
        self.drain_frames()

    def start_capture(self, level_callback: Callable[[float], None] | None = None) -> tuple[bool, str]:
        """Start capturing microphone audio without re-calibrating if already calibrated."""
        with self._lock:
            self._level_callback = level_callback
            if self._running:
                return True, "Microphone already capturing."
            self.clear_frames()

            devices = self.list_devices()
            if not devices:
                return False, "No microphone input devices available."

            # Backend 1: sounddevice (supports 16 kHz directly or hardware rate + resampling)
            try:
                import sounddevice as sd

                dev_arg = None
                if self.selected_device_id != "default" and self.selected_device_id.isdigit():
                    dev_arg = int(self.selected_device_id)

                capture_rate = self.sample_rate
                try:
                    dev_info = sd.query_devices(dev_arg, "input")
                    hw_rate = int(dev_info.get("default_samplerate", self.sample_rate))
                except Exception:
                    hw_rate = self.sample_rate

                for try_rate in (self.sample_rate, hw_rate):
                    try:
                        blk = int(try_rate * self.frame_ms / 1000)

                        def _sd_callback(indata: object, frames: int, time_info: object, status: object, r: int = try_rate) -> None:
                            samples = (
                                indata[:, 0].tolist()  # type: ignore[index]
                                if hasattr(indata, "tolist")
                                else [float(x[0]) for x in indata]  # type: ignore[index]
                            )
                            if r != self.sample_rate:
                                samples = resample_linear(samples, r, self.sample_rate)
                            for idx in range(0, len(samples), self.frame_samples):
                                chunk = samples[idx : idx + self.frame_samples]
                                if chunk:
                                    self.push_frame(chunk)

                        stream = sd.InputStream(
                            samplerate=try_rate,
                            channels=1,
                            blocksize=blk,
                            device=dev_arg,
                            dtype="float32",
                            callback=_sd_callback,
                        )
                        stream.start()
                        capture_rate = try_rate
                        self._stream = stream
                        self._running = True
                        if not self._calibrated:
                            self.calibrate_noise_floor()
                        return True, f"Microphone capturing via sounddevice ({capture_rate} Hz)."
                    except Exception:
                        continue
            except Exception as exc:
                logger.debug("sounddevice capture unavailable, trying QtMultimedia: %s", exc)

            # Backend 2: PySide6 QtMultimedia (only when a live non-offscreen Qt event loop exists)
            try:
                import os
                from PySide6.QtCore import QCoreApplication
                from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

                if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or QCoreApplication.instance() is None:
                    raise RuntimeError("Headless/offscreen Qt mode; use standby capture.")

                chosen = QMediaDevices.defaultAudioInput()
                for dev in QMediaDevices.audioInputs():
                    dev_id = bytes(dev.id()).decode("utf-8", errors="ignore")
                    if self.selected_device_id in (dev_id, dev.description()):
                        chosen = dev
                        break

                if chosen.isNull():
                    return False, "No valid audio input device found."

                fmt = QAudioFormat()
                fmt.setSampleRate(self.sample_rate)
                fmt.setChannelCount(1)
                fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
                if not chosen.isFormatSupported(fmt):
                    pref = chosen.preferredFormat()
                    fmt.setSampleRate(pref.sampleRate() or self.sample_rate)
                    fmt.setChannelCount(1)
                    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)

                actual_rate = fmt.sampleRate() or self.sample_rate
                source = QAudioSource(chosen, fmt)
                io_dev = source.start()
                if io_dev is not None:
                    def _on_ready_read() -> None:
                        raw = bytes(io_dev.readAll())
                        floats = pcm16_bytes_to_floats(raw)
                        if actual_rate != self.sample_rate:
                            floats = resample_linear(floats, actual_rate, self.sample_rate)
                        for idx in range(0, len(floats), self.frame_samples):
                            chunk = floats[idx : idx + self.frame_samples]
                            if chunk:
                                self.push_frame(chunk)

                    io_dev.readyRead.connect(_on_ready_read)
                    self._qt_source = source
                    self._qt_io = io_dev
                    self._running = True
                    if not self._calibrated:
                        self.calibrate_noise_floor()
                    return True, f"Microphone capturing via QtMultimedia ({chosen.description()} @ {actual_rate} Hz)."
            except Exception as exc:
                logger.debug("QtMultimedia capture unavailable: %s", exc)

            # Virtual/software standby mode (allows test/injected frames without crashing)
            self._running = True
            if not self._calibrated:
                self.calibrate_noise_floor()
            return True, "Microphone armed in virtual/standby capture mode."

    def stop_capture(self) -> None:
        with self._lock:
            self._running = False
            self.clear_frames()
            if self._stream is not None:
                try:
                    self._stream.stop()  # type: ignore[attr-defined]
                    self._stream.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
                self._stream = None
            if self._qt_source is not None:
                try:
                    self._qt_source.stop()  # type: ignore[attr-defined]
                except Exception:
                    pass
                self._qt_source = None
                self._qt_io = None
