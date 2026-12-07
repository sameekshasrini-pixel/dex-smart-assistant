"""Local 'Hey DEX' wake-word detection without per-frame cloud requests."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from dex.voice.microphone import compute_rms

WAKE_PHRASES: tuple[str, ...] = (
    "hey dex",
    "hi dex",
    "hey decks",
    "hey daks",
    "hey tex",
    "hey desk",
    "hey dix",
    "hey dexter",
    "hey tax",
    "a decks",
    "hey text",
    "a dex",
    "ok dex",
    "okay dex",
    "हे डेक्स",
    "हे डैक्स",
    "ಹೇ ಡೆಕ್ಸ್",
)

FALSE_POSITIVE_NEIGHBORS: frozenset[str] = frozenset(
    {
        "index",
        "pokedex",
        "codex",
        "spandex",
        "vertex",
        "vortex",
        "apex",
        "complex",
        "hex",
        "hey alex",
        "hey max",
        "hey rex",
        "hey siri",
        "hey google",
    }
)


@dataclass(frozen=True, slots=True)
class WakeDetectionResult:
    """Result of evaluating audio or a local transcript snippet for the wake phrase."""

    detected: bool
    confidence: float
    matched_phrase: str
    remainder_command: str = ""


class WakeWordDetector:
    """Detects 'Hey DEX' locally with sensitivity control and false-positive filtering."""

    def __init__(self, sensitivity: float = 0.6) -> None:
        self.sensitivity = max(0.1, min(1.0, sensitivity))
        self._active_acoustic_frames = 0

    def set_sensitivity(self, sensitivity: float) -> None:
        self.sensitivity = max(0.1, min(1.0, sensitivity))

    def detect_acoustic_trigger(self, frame_samples: list[float], noise_floor_rms: float) -> bool:
        """Fast local acoustic onset check (never makes any cloud API call)."""
        rms = compute_rms(frame_samples)
        threshold = max(0.025, noise_floor_rms * (2.6 - self.sensitivity * 1.1))
        if rms >= threshold:
            self._active_acoustic_frames += 1
        else:
            self._active_acoustic_frames = 0
        return self._active_acoustic_frames >= 2

    def match_transcript(self, text: str) -> WakeDetectionResult:
        """Match 'Hey DEX' and variants in locally decoded speech while rejecting false triggers."""
        cleaned = " ".join(text.strip().split())
        if not cleaned:
            return WakeDetectionResult(detected=False, confidence=0.0, matched_phrase="")

        lowered = cleaned.lower()

        # Explicit false-positive guard for phonetically similar unrelated words
        for bad in FALSE_POSITIVE_NEIGHBORS:
            if re.search(rf"\b{re.escape(bad)}\b", lowered) and "hey dex" not in lowered:
                return WakeDetectionResult(detected=False, confidence=0.0, matched_phrase="")

        # Direct regex match at start or after punctuation/filler
        for phrase in WAKE_PHRASES:
            pattern = re.compile(
                rf"(?:^|[\s,;.!?])({re.escape(phrase)})(?:[\s,;.!?]+(.*))?$",
                flags=re.IGNORECASE,
            )
            match = pattern.search(lowered)
            if match:
                matched = match.group(1)
                start_idx = match.start(1)
                end_idx = match.end(1)
                remainder = cleaned[end_idx:].lstrip(" ,.:;!?-")
                # Preserve original case for remainder
                if start_idx > 0 and not remainder:
                    remainder = ""
                return WakeDetectionResult(
                    detected=True,
                    confidence=0.97 if phrase == "hey dex" else 0.88,
                    matched_phrase=matched,
                    remainder_command=remainder,
                )

        # Fuzzy two-word prefix check modulated by sensitivity
        words = lowered.split()
        if len(words) >= 2:
            prefix = f"{words[0]} {words[1]}"
            ratio = SequenceMatcher(None, prefix, "hey dex").ratio()
            min_ratio = 0.88 - (self.sensitivity - 0.5) * 0.22  # ~0.77..0.95
            if ratio >= min_ratio and words[1] not in ("alex", "max", "rex", "siri", "google"):
                raw_words = cleaned.split()
                remainder = " ".join(raw_words[2:]).lstrip(" ,.:;!?-")
                return WakeDetectionResult(
                    detected=True,
                    confidence=round(ratio, 3),
                    matched_phrase=prefix,
                    remainder_command=remainder,
                )

        return WakeDetectionResult(detected=False, confidence=0.0, matched_phrase="")
