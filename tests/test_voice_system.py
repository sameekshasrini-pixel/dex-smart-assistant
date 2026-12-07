"""Tests for Phase 2 Voice System: wake word, VAD, AEC, gating, STT, TTS, and pipeline."""

from __future__ import annotations

import math
from pathlib import Path

from dex.app.lifecycle import DexLifecycle
from dex.voice.audio_processing import EchoCanceller, SpeechGatingFilter
from dex.voice.microphone import MicrophoneManager, compute_rms, resample_linear
from dex.voice.speech_output import SoundFeedback, extract_fish_reference_id, format_response_for_length
from dex.voice.transcription import normalize_code_switched_text
from dex.voice.vad import SileroVAD, SpeechEndpointDetector
from dex.voice.wake_word import WakeWordDetector


def _sine_frame(freq: float = 440.0, amp: float = 0.25, n: int = 480, sr: int = 16000) -> list[float]:
    return [amp * math.sin(2.0 * math.pi * freq * i / sr) for i in range(n)]


def test_wake_word_detection_and_false_positive_filtering() -> None:
    detector = WakeWordDetector(sensitivity=0.6)

    hit = detector.match_transcript("Hey DEX, open Chrome")
    assert hit.detected is True
    assert hit.remainder_command == "open Chrome"

    hi_hit = detector.match_transcript("हे डेक्स, Notepad खोलो")
    assert hi_hit.detected is True

    kn_hit = detector.match_transcript("ಹೇ ಡೆಕ್ಸ್, Chrome ತೆರೆ")
    assert kn_hit.detected is True

    for false_phrase in ("open index file", "pokedex search", "hey alex turn on lights"):
        miss = detector.match_transcript(false_phrase)
        assert miss.detected is False


def test_vad_endpointing_and_echo_cancellation() -> None:
    mic = MicrophoneManager()
    noise_frames = [[0.002] * 480 for _ in range(4)]
    floor = mic.calibrate_noise_floor(noise_frames)
    assert mic.is_calibrated is True
    assert floor > 0.0

    vad = SileroVAD(threshold=0.45, noise_floor_rms=floor)
    endpoint = SpeechEndpointDetector(vad=vad, frame_ms=30, min_speech_ms=60, end_silence_ms=120)

    speech = _sine_frame(380.0, 0.35)
    silence = [0.001] * 480

    # Feed speech then silence -> utterance emitted
    events = [endpoint.process_frame(speech) for _ in range(4)]
    assert any(e.started for e in events)
    ended = None
    for _ in range(6):
        ev = endpoint.process_frame(silence)
        if ev.ended:
            ended = ev
            break
    assert ended is not None and ended.utterance_frames is not None

    # Echo cancellation suppresses DEX's own TTS playback
    aec = EchoCanceller(enabled=True)
    gate = SpeechGatingFilter(enabled=True)
    aec.notify_playback_started()
    dec = gate.evaluate(_sine_frame(440.0, 0.08), noise_floor_rms=floor, echo_canceller=aec)
    assert dec.allow_frame is False
    assert dec.reason == "self_echo_suppressed"
    aec.notify_playback_stopped()


def test_multilingual_code_switching_tts_and_pipeline(tmp_path: Path) -> None:
    assert normalize_code_switched_text("mujhe notpad open karke 2 notes likhna hai") == "mujhe Notepad open karke 2 notes likhna hai"
    assert normalize_code_switched_text("krome open maadi") == "Chrome open maadi"

    assert format_response_for_length("First sentence. Second sentence.", "brief") == "First sentence."
    chimes = SoundFeedback()
    wav = chimes.build_cue_wav("wake")
    assert wav.startswith(b"RIFF")
    assert extract_fish_reference_id("https://fish.audio/m/933563129e564b19a115bedd57b7406a/") == "933563129e564b19a115bedd57b7406a"
    assert extract_fish_reference_id("abc123456789") == "abc123456789"

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.config.general.interaction_mode = "wake_word"
        lc.voice.refresh_settings()
        res = lc.voice.process_utterance([_sine_frame()], mock_transcript="Hey DEX, what time is it?")
        assert res is not None
        assert "what time is it" in res.text.lower()
        assert compute_rms(_sine_frame(amp=0.2)) > 0.1
        resampled = resample_linear(_sine_frame(n=1440, sr=48000), 48000, 16000)
        assert len(resampled) == 480

        # Regression: gated silence frames in VoicePipeline._loop must end speech (not stick in Listening)
        import time

        dispatched: list[str] = []
        lc.voice._on_command = lambda r: dispatched.append(r.text)
        lc.voice.transcriber.transcribe = lambda *a, **kw: type(  # type: ignore[method-assign]
            "R", (), {"text": "Hey DEX, what's today's date?", "language": "en", "confidence": 0.95, "backend": "mock", "error": ""}
        )()
        lc.voice._running = True
        import threading

        worker = threading.Thread(target=lc.voice._loop, daemon=True)
        worker.start()
        try:
            for _ in range(5):
                lc.voice.microphone.push_frame(_sine_frame(amp=0.35))
            # Push low-amplitude silence frames (gated by SpeechGatingFilter)
            for _ in range(30):
                lc.voice.microphone.push_frame([0.0005] * 480)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline and not dispatched:
                time.sleep(0.05)
            assert dispatched == ["what's today's date?"]
        finally:
            lc.voice._running = False
            worker.join(timeout=1.0)

        # Fish Audio reference_id payload check
        import json as _json
        import urllib.request

        lc.config.voice.tts_provider = "fish_audio"
        lc.config.voice.tts_speed = 1.1
        lc.config.voice.fish_audio_reference_id = "https://fish.audio/m/933563129e564b19a115bedd57b7406a/"
        lc.secrets.set_secret("FISH_AUDIO_API_KEY", "fish_test_key")
        assert lc.voice.tts.resolve_fish_reference_id() == "933563129e564b19a115bedd57b7406a"

        captured_req: list[urllib.request.Request] = []

        class _DummyResp:
            def __enter__(self) -> _DummyResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                return b"ID3fake_mp3"

        orig_urlopen = urllib.request.urlopen
        orig_play = lc.voice.tts._play_audio_file_bytes
        try:
            urllib.request.urlopen = lambda req, timeout=10: (captured_req.append(req), _DummyResp())[1]  # type: ignore[assignment]
            lc.voice.tts._play_audio_file_bytes = lambda *a, **kw: None  # type: ignore[method-assign]
            assert lc.voice.tts._speak_fish_audio("Hello from Fish Audio") is True
            sent = _json.loads(captured_req[0].data.decode("utf-8"))
            assert sent["reference_id"] == "933563129e564b19a115bedd57b7406a"
            assert sent["format"] == "mp3"
            assert "speed" in sent["prosody"]
        finally:
            urllib.request.urlopen = orig_urlopen
            lc.voice.tts._play_audio_file_bytes = orig_play  # type: ignore[method-assign]
    finally:
        lc.shutdown()


def test_wake_word_variants_and_hybrid_cloud_first_stt(tmp_path: Path) -> None:
    detector = WakeWordDetector(sensitivity=0.6)
    desk_hit = detector.match_transcript("Hey desk, play Chikni Chameli")
    assert desk_hit.detected is True
    assert desk_hit.remainder_command == "play Chikni Chameli"

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.config.voice.recognition_mode = "hybrid"
        lc.config.voice.local_model = "base"
        lc.secrets.set_secret("GEMINI_API_KEY", "test_gemini_key")
        lc.secrets.set_secret("GROQ_API_KEY", "test_groq_key")

        from dex.voice.transcription import TranscriptionResult

        cloud_calls: list[str] = []
        lc.voice.transcriber._transcribe_gemini_audio = lambda wav, key, lang: (  # type: ignore[method-assign]
            cloud_calls.append(f"gemini:{lang}"),
            TranscriptionResult(text="ಕನ್ನಡ", language="kn", confidence=0.92, backend="gemini_audio"),
        )[1]
        lc.voice.transcriber._transcribe_groq_whisper = lambda wav, key, lang: (  # type: ignore[method-assign]
            cloud_calls.append(f"groq:{lang}"),
            TranscriptionResult(text="Play Chikni Chameli", language="en", confidence=0.93, backend="groq_whisper"),
        )[1]

        lc.config.voice.recognition_language = "kn"
        res_kn = lc.voice.transcriber.transcribe([_sine_frame()])
        assert res_kn.backend == "gemini_audio"
        lc.config.voice.recognition_language = "en"
        res_en = lc.voice.transcriber.transcribe([_sine_frame()])
        assert res_en.backend == "groq_whisper"
        assert "gemini:kn" in cloud_calls and "groq:en" in cloud_calls
    finally:
        lc.shutdown()


def test_gemini_audio_stt_404_discovers_model_without_type_error(tmp_path: Path) -> None:
    import io
    import json as _json
    import urllib.error
    import urllib.request

    from dex.ai.gemini_client import GeminiClient

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_urlopen = urllib.request.urlopen
    orig_discover = GeminiClient._discover_generate_models
    try:
        calls: list[str] = []

        class _FakeResp:
            def __init__(self, body: dict[str, object]) -> None:
                self._raw = _json.dumps(body).encode("utf-8")

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                return self._raw

        def fake_urlopen(req: urllib.request.Request, timeout: float = 8.0) -> _FakeResp:
            calls.append(req.full_url)
            if "gemini-discovered-flash:" not in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, io.BytesIO(b""))  # type: ignore[arg-type]
            return _FakeResp({"candidates": [{"content": {"parts": [{"text": "ನಮಸ್ಕಾರ"}]}}]})

        urllib.request.urlopen = fake_urlopen  # type: ignore[assignment]
        GeminiClient._discover_generate_models = staticmethod(lambda api_key, timeout=8.0: ["gemini-discovered-flash"])  # type: ignore[method-assign]

        res = lc.voice.transcriber._transcribe_gemini_audio(b"RIFF\x00\x00\x00\x00WAVE", "fake_key", "kn")
        assert res.backend == "gemini_audio"
        assert res.text == "ನಮಸ್ಕಾರ"
        assert any("gemini-discovered-flash" in u for u in calls)
    finally:
        urllib.request.urlopen = orig_urlopen
        GeminiClient._discover_generate_models = orig_discover  # type: ignore[method-assign]
        lc.shutdown()
