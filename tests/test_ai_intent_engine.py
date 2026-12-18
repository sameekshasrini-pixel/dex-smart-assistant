"""Tests for Phase 3 AI Brain, Typed Action Routing, Confidence, and Compound Parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from dex.ai.schema import TypedAction
from dex.app.lifecycle import DexLifecycle


def test_typed_action_blocks_arbitrary_shell() -> None:
    with pytest.raises(ValueError):
        TypedAction(intent="arbitrary_shell_execution")


def test_compound_multilingual_and_focus_routing(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        # Compound Notepad instruction
        res1, assess1 = lc.router.route("Hey DEX, open Notepad, type Meeting Summary and save it as Meeting Notes")
        assert assess1.executable is True
        intents1 = [a.intent for a in res1.actions]
        assert intents1 == ["open_app", "wait_app_ready", "type_text", "file_save_as"]
        assert res1.actions[2].requires_confirmation is True
        assert res1.actions[3].requires_confirmation is True

        # Hinglish & Kanglish support
        res_hi, _ = lc.router.route("Hey DEX, mujhe Notepad open karke ek note likhna hai")
        assert res_hi.actions[0].intent == "open_app"
        assert res_hi.actions[0].args["app"] == "notepad"

        res_kn, _ = lc.router.route("Hey DEX, Chrome open maadi")
        assert res_kn.actions[0].intent == "open_app"
        assert res_kn.actions[0].args["app"] == "chrome"

        # Ambiguous low-confidence command asks clarification instead of guessing
        res_amb, assess_amb = lc.router.route("open")
        assert assess_amb.executable is False
        assert "what would you like" in assess_amb.clarification_question.lower()

        # App focus continuity: open Chrome -> subsequent search refers to Chrome
        lc.submit_text_command("Open Chrome")
        assert lc.apps.get_focused_app() == "chrome"
        res_follow, _ = lc.router.route("Search for SketchUp tutorials", focused_app=lc.apps.get_focused_app())
        assert res_follow.actions[0].intent == "browser_search"
        assert res_follow.actions[0].args["app"] == "chrome"
    finally:
        lc.shutdown()


def test_ai_provider_fallback_to_gemini_mock(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="darwin", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.secrets.set_secret("GROQ_API_KEY", "gsk_test_invalid")
        lc.secrets.set_secret("GEMINI_API_KEY", "AIza_test_mock")

        def fail_groq(*args: object, **kwargs: object) -> str:
            raise RuntimeError("Groq unreachable")

        def ok_gemini(*args: object, **kwargs: object) -> str:
            return (
                '{"actions": [{"intent": "open_app", "args": {"app": "calculator"}, '
                '"confidence": 0.96, "description": "Open Calculator"}], "reply_text": "Opening Calculator."}'
            )

        lc.router.groq.chat_completion = fail_groq  # type: ignore[method-assign]
        lc.router.gemini.generate_text = ok_gemini  # type: ignore[method-assign]

        res, assess = lc.router.route("launch my calc app")
        assert assess.executable is True
        assert res.provider == "gemini"
        assert res.actions[0].intent == "open_app"
        assert res.actions[0].args["app"] == "calculator"

        # Arg alias normalization for Groq responses (app_name / quantity='100 grams' / product)
        def alias_groq(*args: object, **kwargs: object) -> str:
            return (
                '{"actions": ['
                '{"intent": "open_app", "args": {"app_name": "Calculator"}, "confidence": 0.95},'
                '{"intent": "shop_add_to_cart", "args": {"product": "paneer", "quantity": "100 grams"}, "confidence": 0.9}'
                ']}'
            )

        lc.router.groq.chat_completion = alias_groq  # type: ignore[method-assign]
        res_alias, _ = lc.router.route("open calculator and order 100 grams of paneer")
        assert res_alias.actions[0].args["app"] == "Calculator"
        assert res_alias.actions[1].args["item"] == "paneer"
        assert res_alias.actions[1].args["quantity"] == 1
        assert res_alias.actions[1].args["variant"] == "100 grams"

        # Gemini dynamic model discovery fallback on 404
        import json as _json
        import sys as _sys
        import urllib.error
        import urllib.request
        from dex.ai.gemini_client import GeminiClient

        fresh_gemini = GeminiClient(lc.config, lc.secrets)
        fresh_gemini._discover_generate_models = lambda *a: ["gemini-discovered-flash"]  # type: ignore[method-assign]
        orig_urlopen = urllib.request.urlopen

        class _MockGeminiOk:
            def __enter__(self) -> _MockGeminiOk:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                return _json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": "Screen shows DEX."}]}}]}
                ).encode("utf-8")

        def _mock_urlopen(req: urllib.request.Request, timeout: float = 10) -> object:
            if "gemini-discovered-flash" in req.full_url:
                return _MockGeminiOk()
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)  # type: ignore[arg-type]

        # Force REST fallback path to test dynamic discovery
        orig_google = _sys.modules.get("google")
        _sys.modules["google"] = None  # type: ignore[assignment]
        urllib.request.urlopen = _mock_urlopen  # type: ignore[assignment]
        try:
            txt = fresh_gemini.generate_text("Describe screen")
            assert txt == "Screen shows DEX."
            assert fresh_gemini._discovered_model == "gemini-discovered-flash"
        finally:
            urllib.request.urlopen = orig_urlopen
            if orig_google is not None:
                _sys.modules["google"] = orig_google
            else:
                _sys.modules.pop("google", None)
    finally:
        lc.shutdown()


def test_gemini_429_uses_cooldown_instead_of_permanent_blacklist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json as _json
    import sys as _sys
    import time as _time
    import urllib.error
    import urllib.request

    from dex.ai.gemini_client import GeminiClient

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        assert lc.config.ai.gemini_model == "gemini-2.5-flash"
        lc.secrets.set_secret("GEMINI_API_KEY", "AIza_test_mock")
        client = GeminiClient(lc.config, lc.secrets)

        calls: list[str] = []
        fail_429 = {"active": True}

        class _MockOk:
            def __enter__(self) -> _MockOk:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                return _json.dumps({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}).encode("utf-8")

        def _mock_urlopen(req: urllib.request.Request, timeout: float = 10) -> object:
            calls.append(req.full_url)
            if "gemini-2.5-flash:" in req.full_url and fail_429["active"]:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)  # type: ignore[arg-type]
            return _MockOk()

        monkeypatch.setitem(_sys.modules, "google", None)  # type: ignore[arg-type]
        monkeypatch.setattr(urllib.request, "urlopen", _mock_urlopen)

        assert client.generate_text("hello") == "OK"
        assert "gemini-2.5-flash" not in client._dead_models
        assert "gemini-2.5-flash" in client._rate_limited_until

        # After cooldown expires, gemini-2.5-flash is eligible again
        fail_429["active"] = False
        client._discovered_model = None
        client._rate_limited_until["gemini-2.5-flash"] = _time.monotonic() - 1.0
        calls.clear()
        assert client.generate_text("hello again") == "OK"
        assert any("gemini-2.5-flash:" in u for u in calls)
    finally:
        lc.shutdown()
