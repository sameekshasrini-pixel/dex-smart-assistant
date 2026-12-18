"""Windows-specific audio echo cancellation and native speech helpers."""

from __future__ import annotations

import logging
import subprocess
import sys

logger = logging.getLogger("dex.platforms.windows.audio")


class WindowsAudioBackend:
    """Isolated Windows WASAPI/SAPI audio helper."""

    backend_id = "windows_wasapi_apo_or_speex"

    @staticmethod
    def speak_native(text: str, rate: float = 1.0, volume: float = 0.85) -> bool:
        """Speak text using Windows SAPI via PowerShell without shell injection."""
        if sys.platform != "win32" or not text.strip():
            return False
        sapi_rate = max(-10, min(10, int(round((rate - 1.0) * 5))))
        sapi_vol = max(0, min(100, int(round(volume * 100))))
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {sapi_rate}; "
            f"$s.Volume = {sapi_vol}; "
            "$text = [Console]::In.ReadToEnd(); "
            "$s.Speak($text)"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                input=text,
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            return True
        except Exception as exc:
            logger.warning("Windows SAPI TTS failed: %s", exc)
            return False

    @staticmethod
    def transcribe_wav_native(wav_path: str, language: str = "en-IN") -> tuple[str, float]:
        """Attempt offline Windows System.Speech WAV recognition."""
        if sys.platform != "win32":
            return "", 0.0
        safe_lang = language.replace("'", "''")
        safe_path = str(wav_path).replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            f"$culture = New-Object System.Globalization.CultureInfo('{safe_lang}'); "
            "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture); "
            "$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
            f"$rec.SetInputToWaveFile('{safe_path}'); "
            "$res = $rec.Recognize(); "
            "if ($res -ne $null) { Write-Output ($res.Confidence.ToString() + '|' + $res.Text) }"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                text=True,
                capture_output=True,
                timeout=15,
                check=False,
            )
            out = proc.stdout.strip()
            if "|" in out:
                conf_s, text = out.split("|", 1)
                return text.strip(), float(conf_s)
        except Exception as exc:
            logger.debug("Windows native STT unavailable: %s", exc)
        return "", 0.0
