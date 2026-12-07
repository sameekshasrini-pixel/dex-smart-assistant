"""Tests for SecretManager and log secret redaction."""

from __future__ import annotations

import logging
from pathlib import Path

from dex.app.logging_setup import configure_logging, redact_secrets
from dex.security.secrets import SecretManager, mask_secret


def test_mask_secret() -> None:
    assert mask_secret("") == ""
    assert mask_secret("abcd") == "****"
    assert mask_secret("gsk_1234567890abcdef") == "gsk_...cdef"


def test_secret_manager_session_and_env_fallback(monkeypatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_envtestvalue1234")
    mgr = SecretManager(use_keyring=False)

    status = mgr.get_status("GROQ_API_KEY")
    assert status.configured is True
    assert status.source == "env"
    assert mgr.get_secret("GROQ_API_KEY") == "gsk_envtestvalue1234"

    source = mgr.set_secret("GEMINI_API_KEY", "AIzaSyTestSecretKey98765")
    assert source == "env"
    assert mgr.get_secret("GEMINI_API_KEY") == "AIzaSyTestSecretKey98765"

    mgr.delete_secret("GEMINI_API_KEY")
    assert mgr.get_secret("GEMINI_API_KEY") == ""


def test_redact_secrets_and_log_filter(tmp_path: Path) -> None:
    text = "Using GROQ_API_KEY=gsk_supersecret123456 and Bearer tok_abc123xyz"
    redacted = redact_secrets(text, extra_secrets=("my-custom-secret-value",))
    assert "gsk_supersecret123456" not in redacted
    assert "tok_abc123xyz" not in redacted
    assert "[REDACTED]" in redacted

    logger = configure_logging(
        tmp_path / "logs",
        level="INFO",
        secret_provider=lambda: ("custom-secret-token-999",),
    )
    logger.info("Attempted call with custom-secret-token-999 and AIzaSyAbCdEfGhIjKlMnOpQr")
    for h in logger.handlers:
        h.flush()

    log_content = (tmp_path / "logs" / "dex.log").read_text(encoding="utf-8")
    assert "custom-secret-token-999" not in log_content
    assert "AIzaSyAbCdEfGhIjKlMnOpQr" not in log_content
    assert "[REDACTED]" in log_content

    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
