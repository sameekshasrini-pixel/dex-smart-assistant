"""Groq API client for fast natural-language understanding, intent extraction, and chat."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

from dex.app.configuration import DexConfig
from dex.security.secrets import SecretManager

logger = logging.getLogger("dex.ai.groq")

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"


class GroqClient:
    """Configurable Groq client (default model: openai/gpt-oss-20b) with retries and timeouts."""

    def __init__(self, config: DexConfig, secrets: SecretManager) -> None:
        self._config = config
        self._secrets = secrets

    @property
    def is_configured(self) -> bool:
        return bool(self._secrets.get_secret("GROQ_API_KEY"))

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        json_mode: bool = False,
        temperature: float = 0.15,
        max_tokens: int = 800,
    ) -> str:
        """Send chat completion request to Groq with retry and timeout handling."""
        api_key = self._secrets.get_secret("GROQ_API_KEY")
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is not configured.")

        model = self._config.ai.groq_model or "openai/gpt-oss-20b"
        timeout = max(3.0, float(self._config.ai.request_timeout_sec))

        # Prefer official SDK if installed, otherwise use stdlib urllib
        try:
            from groq import Groq  # type: ignore[import-not-found]

            client = Groq(api_key=api_key, timeout=timeout)
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            try:
                resp = client.chat.completions.create(**kwargs)
                return (resp.choices[0].message.content or "").strip()
            except Exception as sdk_exc:
                if json_mode and "json_validate_failed" in str(sdk_exc):
                    kwargs.pop("response_format", None)
                    resp = client.chat.completions.create(**kwargs)
                    return (resp.choices[0].message.content or "").strip()
                raise
        except ImportError:
            pass

        payload_dict: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload_dict["response_format"] = {"type": "json_object"}

        last_err: Exception | None = None
        for attempt in range(2):
            req = urllib.request.Request(
                GROQ_CHAT_URL,
                data=json.dumps(payload_dict).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "DEX-Assistant/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                return str(data["choices"][0]["message"]["content"]).strip()
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                last_err = exc
                logger.warning("Groq request attempt %d failed: %s", attempt + 1, exc)
                if attempt == 0:
                    time.sleep(0.35)
        raise RuntimeError(f"Groq API unavailable: {last_err}")
