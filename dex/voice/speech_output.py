"""Text-to-speech output (Fish Audio, Edge TTS, OS native) and subtle audio chimes."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Literal

from dex.app.configuration import DexConfig
from dex.security.secrets import SecretManager
from dex.voice.audio_processing import EchoCanceller

logger = logging.getLogger("dex.voice.speech_output")

SoundCue = Literal["wake", "listening", "completed", "error", "confirmation"]

DEFAULT_LANGUAGE_VOICES: dict[str, str] = {
    "en": "en-IN-NeerjaNeural",
    "hi": "hi-IN-MadhurNeural",
    "kn": "kn-IN-GaganNeural",
}


def synthesize_tone_wav(frequencies_hz: list[tuple[float, int]], volume: float = 0.22, sample_rate: int = 16000) -> bytes:
    """Generate a subtle multi-tone WAV cue in memory with smooth fade-in/out."""
    pcm = bytearray()
    amp = max(0.02, min(0.5, volume)) * 32767.0
    for freq, duration_ms in frequencies_hz:
        n_samples = max(1, int(sample_rate * duration_ms / 1000))
        fade = max(1, min(n_samples // 4, int(sample_rate * 0.015)))
        for idx in range(n_samples):
            env = 1.0
            if idx < fade:
                env = idx / fade
            elif idx >= n_samples - fade:
                env = (n_samples - idx) / fade
            val = int(round(amp * env * math.sin(2.0 * math.pi * freq * idx / sample_rate)))
            pcm.extend(val.to_bytes(2, byteorder="little", signed=True))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


class SoundFeedback:
    """Plays subtle audio chimes for wake, listening, completion, error, and confirmation."""

    CUE_PATTERNS: dict[SoundCue, list[tuple[float, int]]] = {
        "wake": [(587.33, 65), (880.0, 90)],
        "listening": [(659.25, 65)],
        "completed": [(523.25, 60), (783.99, 95)],
        "error": [(329.63, 95), (246.94, 130)],
        "confirmation": [(587.33, 70), (659.25, 90)],
    }

    def __init__(self, enabled: bool = True, volume: float = 0.2) -> None:
        self.enabled = enabled
        self.volume = volume

    def build_cue_wav(self, cue: SoundCue) -> bytes:
        pattern = self.CUE_PATTERNS[cue]
        return synthesize_tone_wav(pattern, volume=self.volume)

    def play(self, cue: SoundCue, async_play: bool = True) -> None:
        if not self.enabled:
            return
        wav_bytes = self.build_cue_wav(cue)
        if async_play:
            threading.Thread(target=self._play_wav_bytes, args=(wav_bytes,), daemon=True).start()
        else:
            self._play_wav_bytes(wav_bytes)

    @staticmethod
    def _play_wav_bytes(wav_bytes: bytes) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        try:
            if sys.platform == "win32":
                import winsound

                winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)
                return
            if sys.platform == "darwin":
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                    tf.write(wav_bytes)
                    path = Path(tf.name)
                try:
                    from dex.platforms.macos.audio import MacOSAudioBackend

                    MacOSAudioBackend.play_wav(str(path))
                finally:
                    path.unlink(missing_ok=True)
        except Exception as exc:
            logger.debug("Cue playback skipped: %s", exc)


def format_response_for_length(text: str, response_length: str) -> str:
    """Adapt spoken response verbosity to brief / concise / detailed."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return ""
    if response_length == "brief":
        first_sentence = cleaned.split(".")[0].strip()
        return first_sentence + ("." if first_sentence and not first_sentence.endswith((".", "!", "?")) else "")
    if response_length == "concise" and len(cleaned) > 1500:
        cutoff = cleaned.rfind(". ", 0, 1500)
        if cutoff > 200:
            return cleaned[: cutoff + 1].strip()
        return cleaned[:1497].rstrip() + "..."
    return cleaned


def extract_fish_reference_id(raw_value: str) -> str:
    """Extract a Fish Audio voice reference_id from either a raw ID or a fish.audio URL."""
    cleaned = raw_value.strip()
    if not cleaned:
        return ""
    if "fish.audio" in cleaned.lower():
        # Match query param ?id= / ?modelId= or /m/<id> / /voices/<id> or 32-hex UUID
        m_param = re.search(r"(?:modelId|reference_id|id)=([A-Za-z0-9_-]{8,})", cleaned)
        if m_param:
            return m_param.group(1)
        m_path = re.search(r"/(?:m|voices|model|v)/([A-Za-z0-9_-]{8,})", cleaned)
        if m_path:
            return m_path.group(1)
        m_hex = re.search(r"\b([0-9a-fA-F]{32})\b", cleaned)
        if m_hex:
            return m_hex.group(1)
        parts = [p for p in cleaned.rstrip("/").split("/") if p]
        if parts:
            return parts[-1].split("?")[0]
    return cleaned


class SpeechOutputManager:
    """Interchangeable TTS provider manager (Fish Audio, Edge TTS, OS native) with AEC hooks."""

    def __init__(
        self,
        config: DexConfig,
        secrets: SecretManager,
        echo_canceller: EchoCanceller | None = None,
    ) -> None:
        self._config = config
        self._secrets = secrets
        self._echo = echo_canceller
        self._lock = threading.Lock()
        self.last_spoken_text: str = ""
        self.last_provider_used: str = ""
        self.last_error: str = ""

    def _resolve_tts_language(self, text: str, language: str | None = None) -> str:
        """Resolve effective TTS language from script content, explicit argument, and config."""
        if any("\u0c80" <= ch <= "\u0cff" for ch in text):
            return "kn"
        if any("\u0900" <= ch <= "\u097f" for ch in text):
            return "hi"
        lang = (language or self._config.general.language or "en").strip().lower()
        return lang or "en"

    def select_voice(self, language: str | None = None) -> str:
        lang = (language or self._config.general.language or "en").strip().lower()
        if lang == "en" and self._config.voice.tts_voice:
            return self._config.voice.tts_voice
        return DEFAULT_LANGUAGE_VOICES.get(lang, self._config.voice.tts_voice or "en-IN-NeerjaNeural")

    def speak(self, text: str, language: str | None = None, block: bool = False) -> bool:
        """Speak text using configured provider and notify EchoCanceller around playback."""
        formatted = format_response_for_length(text, self._config.voice.response_length)
        if not formatted or not self._config.voice.spoken_responses:
            return False

        self.last_spoken_text = formatted
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return True

        if block:
            return self._speak_sync(formatted, language)
        threading.Thread(target=self._speak_sync, args=(formatted, language), daemon=True).start()
        return True

    def _speak_sync(self, text: str, language: str | None) -> bool:
        with self._lock:
            self.last_error = ""
            if self._echo is not None:
                self._echo.notify_playback_started()
            try:
                active_lang = self._resolve_tts_language(text, language)
                provider = self._config.voice.tts_provider
                # Use Fish Audio for English only; non-English languages (e.g. Hindi/Kannada) use default Edge TTS voice.
                if provider == "fish_audio" and active_lang == "en":
                    if self._speak_fish_audio(text):
                        self.last_provider_used = "fish_audio"
                        logger.info("TTS spoke via fish_audio (lang=%s)", active_lang)
                        return True
                if provider in ("fish_audio", "edge_tts"):
                    voice_id = self.select_voice(active_lang)
                    if self._speak_edge_tts(text, voice_id):
                        self.last_provider_used = "edge_tts"
                        logger.info("TTS spoke via edge_tts (%s, lang=%s)", voice_id, active_lang)
                        return True
                ok = self._speak_os_native(text)
                self.last_provider_used = "os_native" if ok else "none"
                if ok:
                    logger.info("TTS spoke via os_native (lang=%s)", active_lang)
                else:
                    logger.warning("All TTS providers failed (lang=%s): %s", active_lang, self.last_error)
                return ok
            except Exception as exc:
                self.last_provider_used = "none"
                self.last_error = f"TTS playback error: {exc}"
                logger.exception("Unhandled TTS error (lang=%s): %s", language or "auto", exc)
                return False
            finally:
                if self._echo is not None:
                    self._echo.notify_playback_stopped()

    def resolve_fish_reference_id(self) -> str:
        """Resolve Fish Audio voice reference_id from config, tts_voice, or env."""
        if self._config.voice.fish_audio_reference_id.strip():
            return extract_fish_reference_id(self._config.voice.fish_audio_reference_id)
        tts_voice = self._config.voice.tts_voice.strip()
        if tts_voice and "neural" not in tts_voice.lower():
            return extract_fish_reference_id(tts_voice)
        return extract_fish_reference_id(os.environ.get("FISH_AUDIO_REFERENCE_ID", ""))

    def _speak_fish_audio(self, text: str) -> bool:
        api_key = self._secrets.get_secret("FISH_AUDIO_API_KEY")
        if not api_key:
            self.last_error = "FISH_AUDIO_API_KEY is not set in Settings -> AI Providers."
            logger.warning("Fish Audio TTS selected, but FISH_AUDIO_API_KEY is not configured.")
            return False

        ref_id = self.resolve_fish_reference_id()
        configured_model = self._config.voice.fish_audio_model.strip()
        model_candidates = [configured_model] if configured_model else ["s2.1-pro-free", "s3-pro-free", "", "s1"]

        speed = max(0.5, min(2.0, float(self._config.voice.tts_speed)))
        body: dict[str, object] = {"text": text, "format": "mp3"}
        if abs(speed - 1.0) > 0.01:
            body["prosody"] = {"speed": speed}
        if ref_id:
            body["reference_id"] = ref_id

        last_err = ""
        for model_hdr in model_candidates:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "DEX-Assistant/1.0",
            }
            if model_hdr:
                headers["model"] = model_hdr

            req = urllib.request.Request(
                "https://api.fish.audio/v1/tts",
                data=json.dumps(body).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self._config.ai.request_timeout_sec) as resp:
                    audio_bytes = resp.read()
                if not audio_bytes:
                    last_err = "Fish Audio returned empty audio."
                    continue
                self._play_audio_file_bytes(audio_bytes, suffix=".mp3", volume=self._config.voice.tts_volume)
                self.last_error = ""
                return True
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="ignore")[:220]
                except Exception:
                    pass
                last_err = f"HTTP {exc.code}: {err_body or exc.reason}"
                logger.warning("Fish Audio TTS (%s) failed: %s", model_hdr or "default", last_err)
                # Retry next candidate model on 400/402/404; stop immediately on 401 unauthorized
                if exc.code == 401:
                    break
            except Exception as exc:
                last_err = str(exc)
                logger.warning("Fish Audio TTS failed: %s", last_err)
                break

        self.last_error = last_err or "Fish Audio request failed."
        return False

    def _speak_edge_tts(self, text: str, voice: str) -> bool:
        try:
            import edge_tts  # type: ignore[import-not-found]
        except Exception:
            return False

        rate_pct = int(round((self._config.voice.tts_speed - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"

        async def _synth(out_path: str) -> None:
            comm = edge_tts.Communicate(text=text, voice=voice, rate=rate_str)
            await comm.save(out_path)

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
                tmp_path = Path(tf.name)
            asyncio.run(_synth(str(tmp_path)))
            self._play_audio_file_path(tmp_path, volume=self._config.voice.tts_volume)
            return True
        except Exception as exc:
            self.last_error = f"Edge TTS failed ({voice}): {exc}"
            logger.warning("Edge TTS failed (%s), falling back to OS TTS: %s", voice, exc)
            return False
        finally:
            if tmp_path and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def _speak_os_native(self, text: str) -> bool:
        rate = self._config.voice.tts_speed
        vol = self._config.voice.tts_volume
        if sys.platform == "win32":
            from dex.platforms.windows.audio import WindowsAudioBackend

            return WindowsAudioBackend.speak_native(text, rate=rate, volume=vol)
        if sys.platform == "darwin":
            from dex.platforms.macos.audio import MacOSAudioBackend

            return MacOSAudioBackend.speak_native(text, rate=rate, volume=vol)
        return False

    @staticmethod
    def _play_audio_file_bytes(audio_bytes: bytes, suffix: str, volume: float = 0.85) -> None:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
            tf.write(audio_bytes)
            path = Path(tf.name)
        try:
            SpeechOutputManager._play_audio_file_path(path, volume=volume)
        finally:
            path.unlink(missing_ok=True)

    @staticmethod
    def _play_audio_file_path(path: Path, volume: float = 0.85) -> None:
        vol = max(0.0, min(1.0, float(volume)))
        # Fast exact-duration cross-platform playback via PyAV + sounddevice when available
        try:
            import av  # type: ignore[import-not-found]
            import numpy as np  # type: ignore[import-not-found]
            import sounddevice as sd  # type: ignore[import-not-found]

            chunks: list[np.ndarray] = []
            sample_rate = 24000
            with av.open(str(path)) as container:
                stream = container.streams.audio[0]
                sample_rate = stream.rate or 24000
                resampler = av.AudioResampler(format="flt", layout="mono", rate=sample_rate)
                for frame in container.decode(audio=0):
                    for out_frame in resampler.resample(frame):
                        arr = out_frame.to_ndarray().reshape(-1)
                        chunks.append(arr)
            if chunks:
                audio = np.concatenate(chunks) * vol
                sd.play(audio, samplerate=sample_rate, blocking=True)
                return
        except Exception as exc:
            logger.debug("PyAV+sounddevice playback skipped, using OS player: %s", exc)

        if sys.platform == "darwin":
            from dex.platforms.macos.audio import MacOSAudioBackend

            MacOSAudioBackend.play_wav(str(path))
        elif sys.platform == "win32":
            if path.exists():
                try:
                    import ctypes

                    winmm = ctypes.windll.winmm
                    buf = ctypes.create_unicode_buffer(256)
                    err_buf = ctypes.create_unicode_buffer(256)
                    alias = f"dextts_{threading.get_ident()}"
                    rc_open = winmm.mciSendStringW(f'open "{path}" type mpegvideo alias {alias}', buf, 256, 0)
                    if rc_open == 0:
                        try:
                            winmm.mciSendStringW(f"setaudio {alias} volume to {int(round(vol * 1000))}", buf, 256, 0)
                            rc_play = winmm.mciSendStringW(f"play {alias} wait", buf, 256, 0)
                            if rc_play == 0:
                                return
                            winmm.mciGetErrorStringW(rc_play, err_buf, 256)
                            logger.warning("winmm play failed (rc=%s: %s), falling back to MediaPlayer", rc_play, err_buf.value)
                        finally:
                            winmm.mciSendStringW(f"close {alias}", buf, 256, 0)
                    else:
                        winmm.mciGetErrorStringW(rc_open, err_buf, 256)
                        logger.warning("winmm open failed (rc=%s: %s), falling back to MediaPlayer", rc_open, err_buf.value)
                except Exception as exc:
                    logger.warning("Windows winmm playback error, falling back to MediaPlayer: %s", exc)

            safe_path = str(path).replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName presentationCore; "
                "$p = New-Object System.Windows.Media.MediaPlayer; "
                f"$p.Volume = {vol:.2f}; "
                f"$p.Open([uri]'{safe_path}'); "
                "$p.Play(); "
                "$started = Get-Date; "
                "$deadline = $started.AddSeconds(45); "
                "while ((Get-Date) -lt $deadline) { "
                "  Start-Sleep -Milliseconds 100; "
                "  if ($p.NaturalDuration.HasTimeSpan) { "
                "    if ($p.Position -ge $p.NaturalDuration.TimeSpan) { break } "
                "  } elseif (((Get-Date) - $started).TotalSeconds -ge 5) { break } "
                "}; "
                "$p.Close()"
            )
            subprocess.run(
                ["powershell", "-Sta", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True,
                timeout=50,
                check=False,
            )
