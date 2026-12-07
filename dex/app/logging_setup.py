"""Structured logging setup with automatic secret redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable


_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(gsk_[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{12,})"),
    re.compile(r"(sk-[A-Za-z0-9_\-]{12,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
    re.compile(
        r"((?:GROQ_API_KEY|GEMINI_API_KEY|FISH_AUDIO_API_KEY|OPENWEATHER_API_KEY)\s*[=:]\s*)([^\s,;]+)",
        re.IGNORECASE,
    ),
)


def redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Mask known API key patterns and explicit secret strings in log text."""
    result = text
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            result = result.replace(secret, "[REDACTED]")

    for pattern in _SECRET_PATTERNS:
        if pattern.groups == 2:
            result = pattern.sub(r"\1[REDACTED]", result)
        else:
            result = pattern.sub("[REDACTED]", result)
    return result


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips sensitive tokens before records are emitted."""

    def __init__(self, secret_provider: Callable[[], tuple[str, ...]] | None = None) -> None:
        super().__init__()
        self._secret_provider = secret_provider

    def filter(self, record: logging.LogRecord) -> bool:
        extra = self._secret_provider() if self._secret_provider else ()
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg, extra)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(str(v), extra) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a, extra) if isinstance(a, str) else a
                    for a in record.args
                )
        return True


def configure_logging(
    log_dir: Path,
    level: str = "INFO",
    secret_provider: Callable[[], tuple[str, ...]] | None = None,
) -> logging.Logger:
    """Configure root `dex` logger with rotating file and console handlers."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "dex.log"

    logger = logging.getLogger("dex")
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)
    logger.propagate = False

    # Clear existing handlers on reconfiguration
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = SecretRedactingFilter(secret_provider=secret_provider)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(numeric_level)
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(redactor)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger
