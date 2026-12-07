"""DEX Voice System: microphone capture, VAD, AEC/gating, wake word, STT, TTS, and pipeline."""

from dex.voice.audio_processing import EchoCanceller, SpeechGatingFilter
from dex.voice.microphone import AudioDevice, MicrophoneManager, compute_rms
from dex.voice.pipeline import VoicePipeline
from dex.voice.speech_output import SoundFeedback, SpeechOutputManager
from dex.voice.transcription import HybridTranscriber, TranscriptionResult
from dex.voice.vad import SileroVAD, SpeechEndpointDetector
from dex.voice.wake_word import WakeWordDetector

__all__ = [
    "AudioDevice",
    "EchoCanceller",
    "HybridTranscriber",
    "MicrophoneManager",
    "SileroVAD",
    "SoundFeedback",
    "SpeechEndpointDetector",
    "SpeechGatingFilter",
    "SpeechOutputManager",
    "TranscriptionResult",
    "VoicePipeline",
    "WakeWordDetector",
    "compute_rms",
]
