"""Secure credential storage using OS keyring with environment fallback."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

try:
    import keyring
    from keyring.errors import KeyringError
except Exception:  # pragma: no cover - optional runtime dependency fallback
    keyring = None  # type: ignore[assignment]
    KeyringError = Exception  # type: ignore[misc,assignment]


logger = logging.getLogger("dex.security.secrets")

SERVICE_NAME = "DEXPersonalAssistant"

KNOWN_SECRET_KEYS: tuple[str, ...] = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "FISH_AUDIO_API_KEY",
    "OPENWEATHER_API_KEY",
)


@dataclass(frozen=True, slots=True)
class SecretStatus:
    """Status summary of a credential without exposing its raw value."""

    key: str
    configured: bool
    source: str  # "keyring" | "env" | "none"
    masked_preview: str


def mask_secret(value: str) -> str:
    """Return a non-sensitive masked representation of a secret."""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:4]}...{cleaned[-4:]}"


class SecretManager:
    """Manages API keys securely across Windows Credential Manager, macOS Keychain, and env."""

    def __init__(self, service_name: str = SERVICE_NAME, use_keyring: bool = True) -> None:
        self.service_name = service_name
        self._use_keyring = use_keyring and keyring is not None
        self._session_cache: dict[str, str] = {}

    @property
    def keyring_available(self) -> bool:
        """Whether an OS keyring backend is available."""
        if not self._use_keyring or keyring is None:
            return False
        try:
            backend = keyring.get_keyring()
            return backend is not None and "fail" not in type(backend).__name__.lower()
        except Exception:
            return False

    def get_secret(self, key: str) -> str:
        """Retrieve a secret from session cache, OS keyring, or environment."""
        if key in self._session_cache and self._session_cache[key]:
            return self._session_cache[key]

        if self._use_keyring and keyring is not None:
            try:
                value = keyring.get_password(self.service_name, key)
                if value:
                    cleaned = value.strip()
                    self._session_cache[key] = cleaned
                    return cleaned
            except PermissionError:
                self._use_keyring = False
            except OSError as exc:
                if getattr(exc, "winerror", None) == 5:
                    self._use_keyring = False
            except Exception:
                pass

        env_val = os.environ.get(key, "").strip()
        if env_val:
            self._session_cache[key] = env_val
        return env_val

    def set_secret(self, key: str, value: str) -> str:
        """Store a secret in OS keyring if available, else session cache. Returns storage source."""
        cleaned = value.strip()
        if not cleaned:
            self.delete_secret(key)
            return "none"

        if self._use_keyring and keyring is not None:
            try:
                keyring.set_password(self.service_name, key, cleaned)
                self._session_cache[key] = cleaned
                return "keyring"
            except Exception as exc:
                logger.warning("Keyring save failed for %s, using session fallback: %s", key, exc)

        self._session_cache[key] = cleaned
        return "env"

    def delete_secret(self, key: str) -> None:
        """Remove a secret from OS keyring and session cache."""
        self._session_cache.pop(key, None)
        if self._use_keyring and keyring is not None:
            try:
                if keyring.get_password(self.service_name, key) is not None:
                    keyring.delete_password(self.service_name, key)
            except Exception as exc:
                logger.warning("Keyring delete failed for %s: %s", key, exc)

    def get_status(self, key: str) -> SecretStatus:
        """Inspect whether a secret is configured and where it came from."""
        if self._use_keyring and keyring is not None:
            try:
                kr_val = keyring.get_password(self.service_name, key)
                if kr_val:
                    return SecretStatus(
                        key=key,
                        configured=True,
                        source="keyring",
                        masked_preview=mask_secret(kr_val),
                    )
            except PermissionError:
                self._use_keyring = False
            except OSError as exc:
                if getattr(exc, "winerror", None) == 5:
                    self._use_keyring = False
            except Exception:
                pass

        cached = self._session_cache.get(key, "")
        if cached:
            return SecretStatus(
                key=key,
                configured=True,
                source="session",
                masked_preview=mask_secret(cached),
            )

        env_val = os.environ.get(key, "").strip()
        if env_val:
            return SecretStatus(
                key=key,
                configured=True,
                source="env",
                masked_preview=mask_secret(env_val),
            )

        return SecretStatus(key=key, configured=False, source="none", masked_preview="")

    def active_secret_values(self) -> tuple[str, ...]:
        """Return cached/env secret values for log redaction without blocking on keyring I/O."""
        values: list[str] = []
        for key in KNOWN_SECRET_KEYS:
            val = self._session_cache.get(key) or os.environ.get(key, "").strip()
            if val:
                values.append(val)
        return tuple(values)
