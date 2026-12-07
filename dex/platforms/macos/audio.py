"""macOS-specific audio echo cancellation and native speech helpers."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys

logger = logging.getLogger("dex.platforms.macos.audio")


class MacOSAudioBackend:
    """Isolated macOS CoreAudio VoiceProcessing and `say` helper."""

    backend_id = "macos_coreaudio_voiceprocessing"

    @staticmethod
    def speak_native(text: str, rate: float = 1.0, volume: float = 0.85, voice: str = "") -> bool:
        """Speak text using macOS `say` without invoking Apple code on Windows."""
        if sys.platform != "darwin" or not text.strip():
            return False
        say_bin = shutil.which("say") or "/usr/bin/say"
        wpm = max(90, min(360, int(round(180 * rate))))
        cmd = [say_bin, "-r", str(wpm)]
        if voice:
            cmd.extend(["-v", voice])
        cmd.append(text)
        try:
            subprocess.run(cmd, capture_output=True, timeout=30, check=False)
            return True
        except Exception as exc:
            logger.warning("macOS `say` failed: %s", exc)
            return False

    @staticmethod
    def play_wav(wav_path: str) -> bool:
        """Play a WAV file via macOS `afplay`."""
        if sys.platform != "darwin":
            return False
        afplay_bin = shutil.which("afplay") or "/usr/bin/afplay"
        try:
            subprocess.run([afplay_bin, wav_path], capture_output=True, timeout=30, check=False)
            return True
        except Exception as exc:
            logger.warning("macOS `afplay` failed: %s", exc)
            return False
