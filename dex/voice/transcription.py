"""Hybrid local + cloud speech recognition supporting English, Hindi, Kannada, and code-switching."""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from dex.app.configuration import DexConfig
from dex.security.permissions import PermissionManager
from dex.security.secrets import SecretManager
from dex.voice.microphone import compute_rms, floats_to_pcm16_bytes

logger = logging.getLogger("dex.voice.transcription")

SUPPORTED_LANGUAGES: frozenset[str] = frozenset({"auto", "en", "hi", "kn"})

CODE_SWITCH_CANONICAL_TERMS: dict[str, str] = {
    "krome": "Chrome",
    "chrome": "Chrome",
    "notpad": "Notepad",
    "notepad": "Notepad",
    "textedit": "TextEdit",
    "vs code": "VS Code",
    "vscode": "VS Code",
    "calculator": "Calculator",
    "youtube": "YouTube",
    "swiggy": "Swiggy",
    "instamart": "Instamart",
    "amazon": "Amazon",
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
}


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Result from local or cloud STT."""

    text: str
    language: str
    confidence: float
    backend: str
    is_partial: bool = False
    error: str = ""


def frames_to_wav_bytes(frames: list[list[float]], sample_rate: int = 16000) -> bytes:
    """Encode float audio frames into an in-memory 16-bit mono WAV payload."""
    flat = [s for frame in frames for s in frame]
    pcm = floats_to_pcm16_bytes(flat)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def normalize_code_switched_text(text: str) -> str:
    """Preserve canonical app/platform names, numbers, and filenames in mixed-language speech."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return ""
    for variant, canonical in CODE_SWITCH_CANONICAL_TERMS.items():
        cleaned = re.sub(rf"\b{re.escape(variant)}\b", canonical, cleaned, flags=re.IGNORECASE)
    return cleaned


def detect_script_language(text: str, configured_lang: str = "auto") -> str:
    """Infer 'hi', 'kn', or 'en' from Unicode script blocks when language is 'auto'."""
    if configured_lang in ("en", "hi", "kn"):
        return configured_lang
    for ch in text:
        code = ord(ch)
        if 0x0900 <= code <= 0x097F:
            return "hi"
        if 0x0C80 <= code <= 0x0CFF:
            return "kn"
    return "en"


class HybridTranscriber:
    """Runs local STT first (Faster-Whisper/Whisper.cpp/Parakeet/Native) with optional cloud fallback."""

    def __init__(
        self,
        config: DexConfig,
        secrets: SecretManager,
        permissions: PermissionManager,
    ) -> None:
        self._config = config
        self._secrets = secrets
        self._permissions = permissions
        self._faster_whisper_model: object | None = None
        self._loaded_model_name: str = ""
        self._discovered_gemini_model: str = ""
        self._groq_blocked_until: float = 0.0
        self._gemini_blocked_until: float = 0.0

    def available_local_backends(self) -> list[str]:
        backends: list[str] = []
        try:
            import faster_whisper  # noqa: F401  # type: ignore[import-not-found]

            backends.append("faster_whisper")
        except Exception:
            pass
        if shutil.which("whisper-cli") or shutil.which("main"):
            backends.append("whisper_cpp")
        else:
            try:
                import pywhispercpp  # noqa: F401  # type: ignore[import-not-found]

                backends.append("whisper_cpp")
            except Exception:
                pass
        # Never assume Apple MLX works on Windows; only allow parakeet if nemo_asr is actually present
        if sys.platform != "win32" or self._has_nvidia_parakeet():
            if self._has_nvidia_parakeet():
                backends.append("parakeet")
        if sys.platform in ("win32", "darwin"):
            backends.append("native")
        return backends

    @staticmethod
    def _has_nvidia_parakeet() -> bool:
        try:
            import nemo.collections.asr  # noqa: F401  # type: ignore[import-not-found]

            return True
        except Exception:
            return False

    def transcribe(
        self,
        frames: list[list[float]],
        sample_rate: int = 16000,
        partial_callback: Callable[[str], None] | None = None,
        mock_transcript: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe an utterance using local, cloud, or hybrid mode."""
        lang = self._config.voice.recognition_language
        if lang not in SUPPORTED_LANGUAGES:
            lang = "auto"

        if mock_transcript is not None:
            normalized = normalize_code_switched_text(mock_transcript)
            detected = detect_script_language(normalized, lang)
            if partial_callback:
                partial_callback(normalized)
            return TranscriptionResult(
                text=normalized,
                language=detected,
                confidence=0.95,
                backend="injected",
            )

        if not frames:
            return TranscriptionResult(text="", language="en", confidence=0.0, backend="none", error="Empty audio.")
        if max((compute_rms(f) for f in frames if f), default=0.0) < 0.002:
            return TranscriptionResult(text="", language="en", confidence=0.0, backend="none", error="Silent audio.")

        wav_bytes = frames_to_wav_bytes(frames, sample_rate=sample_rate)
        mode = self._config.voice.recognition_mode
        active_lang = lang if lang != "auto" else self._config.general.language
        if active_lang not in ("en", "hi", "kn"):
            active_lang = "auto"

        # PRD 3.2: In hybrid mode, try cloud STT ONCE up front for Hindi/Kannada
        # or small local models (tiny/base) when permitted & keys exist & not in cooldown.
        cloud_attempted = False
        has_active_cloud = (
            (bool(self._secrets.get_secret("GROQ_API_KEY")) and time.monotonic() >= self._groq_blocked_until)
            or (bool(self._secrets.get_secret("GEMINI_API_KEY")) and time.monotonic() >= self._gemini_blocked_until)
        )
        prefer_cloud = (
            mode == "hybrid"
            and self._permissions.get_state("cloud_speech") != "denied"
            and has_active_cloud
            and (active_lang in ("hi", "kn") or self._config.voice.local_model in ("tiny", "base"))
        )
        if prefer_cloud:
            cloud_attempted = True
            cloud_res = self._run_cloud(wav_bytes, active_lang)
            if cloud_res.text:
                if partial_callback:
                    partial_callback(cloud_res.text)
                return cloud_res

        local_result = TranscriptionResult(text="", language="en", confidence=0.0, backend="none")
        if mode in ("local", "hybrid"):
            local_result = self._run_local(wav_bytes, active_lang, partial_callback)
            if local_result.text and (mode == "local" or local_result.confidence >= 0.72 or cloud_attempted):
                return local_result

        if mode in ("cloud", "hybrid") and not cloud_attempted:
            perm = self._permissions.get_state("cloud_speech")
            if perm == "denied":
                if local_result.text:
                    return local_result
                return TranscriptionResult(
                    text="",
                    language="en",
                    confidence=0.0,
                    backend="blocked",
                    error="Cloud speech permission is denied in Permissions Centre.",
                )
            cloud_result = self._run_cloud(wav_bytes, active_lang)
            if cloud_result.text:
                if partial_callback:
                    partial_callback(cloud_result.text)
                return cloud_result

        return local_result

    def _run_local(
        self,
        wav_bytes: bytes,
        language: str,
        partial_callback: Callable[[str], None] | None,
    ) -> TranscriptionResult:
        engine = self._config.voice.local_engine
        temp_wav: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(wav_bytes)
                temp_wav = Path(tf.name)

            if engine == "faster_whisper":
                res = self._transcribe_faster_whisper(temp_wav, language, partial_callback)
                if res.text:
                    return res

            if engine == "whisper_cpp":
                res = self._transcribe_whisper_cpp(temp_wav, language)
                if res.text:
                    return res

            if engine == "parakeet" and self._has_nvidia_parakeet():
                res = self._transcribe_parakeet(temp_wav, language)
                if res.text:
                    return res

            if sys.platform == "win32":
                from dex.platforms.windows.audio import WindowsAudioBackend

                culture = {"hi": "hi-IN", "kn": "kn-IN"}.get(language, "en-IN")
                text, conf = WindowsAudioBackend.transcribe_wav_native(str(temp_wav), language=culture)
                if text:
                    norm = normalize_code_switched_text(text)
                    return TranscriptionResult(
                        text=norm,
                        language=detect_script_language(norm, language),
                        confidence=conf or 0.72,
                        backend="windows_native",
                    )
        finally:
            # Respect privacy.retain_audio_recordings: default is False -> delete immediately
            if temp_wav and temp_wav.exists() and not self._config.privacy.retain_audio_recordings:
                try:
                    temp_wav.unlink()
                except OSError:
                    pass

        return TranscriptionResult(
            text="",
            language=language if language != "auto" else "en",
            confidence=0.0,
            backend="local_unavailable",
            error="Local speech model is not installed or produced no speech.",
        )

    def _transcribe_faster_whisper(
        self,
        wav_path: Path,
        language: str,
        partial_callback: Callable[[str], None] | None,
    ) -> TranscriptionResult:
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]

            model_size = self._config.voice.local_model or "base"
            if self._faster_whisper_model is None or self._loaded_model_name != model_size:
                self._faster_whisper_model = WhisperModel(model_size, device="cpu", compute_type="int8")
                self._loaded_model_name = model_size

            lang_arg = None if language == "auto" else language
            init_prompt = "DEX, Chrome, Notepad, Calculator, YouTube, Swiggy, Instamart, Amazon."
            segments, info = self._faster_whisper_model.transcribe(  # type: ignore[attr-defined]
                str(wav_path),
                language=lang_arg,
                initial_prompt=init_prompt,
                beam_size=1,
                vad_filter=False,
            )
            seg_list = list(segments)
            detected = getattr(info, "language", None) or "en"
            # Guard against Whisper hallucinating unrelated languages (e.g., Gujarati/Icelandic)
            if lang_arg is None and detected not in ("en", "hi", "kn"):
                fallback_lang = self._config.general.language if self._config.general.language in ("en", "hi", "kn") else "en"
                segments2, info2 = self._faster_whisper_model.transcribe(  # type: ignore[attr-defined]
                    str(wav_path),
                    language=fallback_lang,
                    initial_prompt=init_prompt,
                    beam_size=1,
                    vad_filter=False,
                )
                seg_list = list(segments2)
                info = info2
                detected = fallback_lang

            parts: list[str] = []
            logprobs: list[float] = []
            for seg in seg_list:
                if float(getattr(seg, "no_speech_prob", 0.0) or 0.0) > 0.75:
                    continue
                txt = seg.text.strip()
                if txt:
                    parts.append(txt)
                    lp = getattr(seg, "avg_logprob", None)
                    if isinstance(lp, (int, float)):
                        logprobs.append(float(lp))
                    if partial_callback:
                        partial_callback(normalize_code_switched_text(" ".join(parts)))
            combined = normalize_code_switched_text(" ".join(parts))
            detected = detected if detected in ("en", "hi", "kn") else detect_script_language(combined, language)
            if logprobs:
                mean_lp = sum(logprobs) / len(logprobs)
                prob = max(0.05, min(0.99, math.exp(mean_lp)))
            else:
                prob = float(getattr(info, "language_probability", 0.65) or 0.65)
            return TranscriptionResult(text=combined, language=detected, confidence=prob, backend="faster_whisper")
        except Exception as exc:
            logger.debug("faster-whisper skipped: %s", exc)
            return TranscriptionResult(text="", language="en", confidence=0.0, backend="faster_whisper", error=str(exc))

    def _transcribe_whisper_cpp(self, wav_path: Path, language: str) -> TranscriptionResult:
        cli = shutil.which("whisper-cli") or shutil.which("main")
        if cli:
            try:
                cmd = [cli, "-f", str(wav_path), "-nt"]
                if language != "auto":
                    cmd.extend(["-l", language])
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25, check=False)
                text = normalize_code_switched_text(proc.stdout)
                if text:
                    return TranscriptionResult(
                        text=text,
                        language=detect_script_language(text, language),
                        confidence=0.82,
                        backend="whisper_cpp",
                    )
            except Exception as exc:
                logger.debug("whisper.cpp CLI failed: %s", exc)
        return TranscriptionResult(text="", language="en", confidence=0.0, backend="whisper_cpp")

    def _transcribe_parakeet(self, wav_path: Path, language: str) -> TranscriptionResult:
        try:
            import nemo.collections.asr as nemo_asr  # type: ignore[import-not-found]

            model = nemo_asr.models.ASRModel.from_pretrained("nvidia/parakeet-tdt-0.6b-v2")
            outputs = model.transcribe([str(wav_path)])
            text = normalize_code_switched_text(str(outputs[0]) if outputs else "")
            return TranscriptionResult(
                text=text,
                language=detect_script_language(text, language),
                confidence=0.88 if text else 0.0,
                backend="parakeet",
            )
        except Exception as exc:
            logger.debug("Parakeet STT skipped: %s", exc)
            return TranscriptionResult(text="", language="en", confidence=0.0, backend="parakeet", error=str(exc))

    def _run_cloud(self, wav_bytes: bytes, language: str) -> TranscriptionResult:
        provider = self._config.voice.cloud_provider
        gemini_key = self._secrets.get_secret("GEMINI_API_KEY") if time.monotonic() >= self._gemini_blocked_until else ""
        groq_key = self._secrets.get_secret("GROQ_API_KEY") if time.monotonic() >= self._groq_blocked_until else ""

        # Gemini multimodal audio handles Kannada script & colloquial speech far better than Whisper
        if language == "kn" and gemini_key:
            res = self._transcribe_gemini_audio(wav_bytes, gemini_key, language)
            if res.text:
                return res

        if provider == "groq" and groq_key:
            res = self._transcribe_groq_whisper(wav_bytes, groq_key, language)
            if res.text:
                return res

        if gemini_key:
            res = self._transcribe_gemini_audio(wav_bytes, gemini_key, language)
            if res.text:
                return res

        if groq_key and provider != "groq":
            res = self._transcribe_groq_whisper(wav_bytes, groq_key, language)
            if res.text:
                return res

        return TranscriptionResult(
            text="",
            language=language if language != "auto" else "en",
            confidence=0.0,
            backend="cloud_unconfigured",
            error="Cloud STT unavailable or unconfigured.",
        )

    def _transcribe_groq_whisper(self, wav_bytes: bytes, api_key: str, language: str) -> TranscriptionResult:
        boundary = f"----DexBoundary{uuid.uuid4().hex}"
        body = bytearray()
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(b'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n')
        body.extend(b"Content-Type: audio/wav\r\n\r\n")
        body.extend(wav_bytes)
        body.extend(b"\r\n")

        fields = {
            "model": "whisper-large-v3-turbo",
            "response_format": "json",
            "temperature": "0",
        }
        if language in ("en", "hi", "kn"):
            fields["language"] = language
        for name, value in fields.items():
            body.extend(f"--{boundary}\r\n".encode())
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
            body.extend(f"{value}\r\n".encode())
        body.extend(f"--{boundary}--\r\n".encode())

        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            data=bytes(body),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "DEX-Assistant/1.0",
            },
            method="POST",
        )
        stt_timeout = min(6.0, float(self._config.ai.request_timeout_sec))
        try:
            with urllib.request.urlopen(req, timeout=stt_timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                text = normalize_code_switched_text(payload.get("text", ""))
                return TranscriptionResult(
                    text=text,
                    language=detect_script_language(text, language),
                    confidence=0.9 if text else 0.0,
                    backend="groq_whisper",
                )
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                self._groq_blocked_until = time.monotonic() + 300.0
            elif exc.code == 429:
                self._groq_blocked_until = time.monotonic() + 60.0
            logger.warning("Groq cloud STT error: %s", exc)
            return TranscriptionResult(text="", language="en", confidence=0.0, backend="groq_whisper", error=str(exc))
        except Exception as exc:
            logger.warning("Groq cloud STT error: %s", exc)
            return TranscriptionResult(text="", language="en", confidence=0.0, backend="groq_whisper", error=str(exc))

    def _transcribe_gemini_audio(self, wav_bytes: bytes, api_key: str, language: str) -> TranscriptionResult:
        from dex.ai.gemini_client import GeminiClient

        candidates_to_try: list[str] = []
        for m in (
            self._discovered_gemini_model,
            self._config.ai.gemini_model,
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-2.0-flash",
        ):
            if m and m not in candidates_to_try:
                candidates_to_try.append(m)

        lang_directive = ""
        if language == "kn":
            lang_directive = " The active language is Kannada: write Kannada speech cleanly in Kannada script (ಕನ್ನಡ), preserving any English app/product names."
        elif language == "hi":
            lang_directive = " The active language is Hindi: write Hindi speech cleanly in Devanagari script (हिंदी), preserving any English app/product names."

        lang_hint = (
            "Transcribe ONLY the exact human speech actually spoken in this audio clip "
            "(English, Hindi in Devanagari script, Kannada in Kannada script, or Indian-English code-switched speech). "
            "Do NOT invent, guess, or complete unspoken commands. "
            "If the audio contains only silence, breathing, background noise, or unintelligible sound, return an empty string."
            f"{lang_directive} Return only the exact spoken words without commentary or quotes."
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": lang_hint},
                        {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav_bytes).decode("ascii")}},
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.0},
        }
        stt_timeout = max(10.0, min(12.0, float(self._config.ai.request_timeout_sec)))
        last_exc: Exception | None = None
        tried: set[str] = set()
        queue = list(candidates_to_try)
        discovered = False
        while queue and len(tried) < 6:
            model = queue.pop(0)
            if model in tried:
                continue
            tried.add(model)
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "DEX-Assistant/1.0"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=stt_timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    candidates = data.get("candidates", [])
                    text = ""
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text = " ".join(p.get("text", "") for p in parts).strip()
                    self._discovered_gemini_model = model
                    norm = normalize_code_switched_text(text)
                    return TranscriptionResult(
                        text=norm,
                        language=detect_script_language(norm, language),
                        confidence=0.88 if norm else 0.0,
                        backend="gemini_audio",
                    )
            except urllib.error.HTTPError as exc:
                last_exc = exc
                logger.warning("Gemini cloud STT (%s) HTTP error: %s", model, exc)
                if exc.code in (401, 403):
                    self._gemini_blocked_until = time.monotonic() + 300.0
                    break
                if exc.code == 404 and not discovered:
                    discovered = True
                    discovered_models = [
                        dm for dm in GeminiClient._discover_generate_models(api_key, timeout=4.0) if dm not in tried
                    ]
                    queue = discovered_models + [m for m in queue if m not in discovered_models]
                elif exc.code != 404:
                    break
            except Exception as exc:
                last_exc = exc
                logger.warning("Gemini cloud STT (%s) error: %s", model, exc)
                break
        return TranscriptionResult(text="", language="en", confidence=0.0, backend="gemini_audio", error=str(last_exc or ""))
