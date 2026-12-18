"""Google Gemini client for screen vision, structured extraction, reasoning, and fallback NLU."""

from __future__ import annotations

import base64
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

from dex.app.configuration import DexConfig
from dex.security.secrets import SecretManager

logger = logging.getLogger("dex.ai.gemini")


class GeminiClient:
    """Google Gemini integration for multimodal screen understanding and text reasoning."""

    def __init__(self, config: DexConfig, secrets: SecretManager) -> None:
        self._config = config
        self._secrets = secrets
        self._discovered_model: str | None = None
        self._dead_models: set[str] = set()
        self._rate_limited_until: dict[str, float] = {}

    def _is_model_available(self, model: str) -> bool:
        if model in self._dead_models:
            return False
        until = self._rate_limited_until.get(model, 0.0)
        if until > 0.0:
            if time.monotonic() < until:
                return False
            self._rate_limited_until.pop(model, None)
        return True

    def _mark_rate_limited(self, model: str, cooldown_sec: float = 60.0) -> None:
        bounded = max(5.0, min(300.0, cooldown_sec))
        self._rate_limited_until[model] = max(
            self._rate_limited_until.get(model, 0.0),
            time.monotonic() + bounded,
        )

    @staticmethod
    def _parse_retry_after(exc: urllib.error.HTTPError, default: float = 60.0) -> float:
        try:
            raw = exc.headers.get("Retry-After") if exc.headers else None
            if raw is not None:
                return max(5.0, min(300.0, float(raw)))
        except (TypeError, ValueError):
            pass
        return default

    @property
    def is_configured(self) -> bool:
        return bool(self._secrets.get_secret("GEMINI_API_KEY"))

    @staticmethod
    def _discover_generate_models(api_key: str, timeout: float = 8.0) -> list[str]:
        """Query Gemini ListModels API to find active Flash/Gemini models when defaults 404."""
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        req = urllib.request.Request(url, headers={"User-Agent": "DEX-Assistant/1.0"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            found: list[str] = []
            for item in data.get("models", []):
                methods = item.get("supportedGenerationMethods", [])
                if "generateContent" not in methods:
                    continue
                name = str(item.get("name", "")).removeprefix("models/")
                if name and not any(bad in name for bad in ("embedding", "aqa", "tts", "imagen", "image", "veo")):
                    found.append(name)
            # Prefer active flash-lite / flash text+vision models first (avoid preview stalls)
            found.sort(key=lambda m: (0 if "flash" in m and "preview" not in m else (1 if "flash" in m else 2), m))
            return found[:6]
        except Exception as exc:
            logger.debug("Gemini ListModels discovery failed: %s", exc)
            return []

    def generate_text(
        self,
        prompt: str,
        system_instruction: str = "",
        json_mode: bool = False,
    ) -> str:
        """Generate text or JSON response from Gemini."""
        return self._generate(
            parts=[{"text": prompt}],
            system_instruction=system_instruction,
            json_mode=json_mode,
        )

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        mime_type: str = "image/png",
        json_mode: bool = False,
    ) -> str:
        """Analyze a desktop screenshot using Gemini Vision."""
        parts: list[dict[str, Any]] = [
            {"text": prompt},
            {
                "inline_data": {
                    "mime_type": mime_type,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }
            },
        ]
        return self._generate(parts=parts, json_mode=json_mode)

    def _generate(
        self,
        parts: list[dict[str, Any]],
        system_instruction: str = "",
        json_mode: bool = False,
    ) -> str:
        api_key = self._secrets.get_secret("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        model = self._config.ai.gemini_model or "gemini-2.5-flash"
        # Gemini API enforces a minimum 10s request deadline
        timeout = max(10.0, min(15.0, float(self._config.ai.request_timeout_sec)))

        candidate_models: list[str] = []
        for m in (
            self._discovered_model,
            model,
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-2.0-flash",
        ):
            if m and m not in candidate_models and self._is_model_available(m):
                candidate_models.append(m)

        # Prefer official google-genai SDK if installed, falling back across candidate models on API errors
        try:
            from google import genai  # type: ignore[import-not-found]
            from google.genai import types  # type: ignore[import-not-found]

            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=int(timeout * 1000)),
            )
            contents: list[Any] = []
            for p in parts:
                if "text" in p:
                    contents.append(p["text"])
                elif "inline_data" in p:
                    raw = base64.b64decode(p["inline_data"]["data"])
                    contents.append(types.Part.from_bytes(data=raw, mime_type=p["inline_data"]["mime_type"]))

            cfg_kwargs: dict[str, Any] = {"temperature": 0.15}
            if system_instruction:
                cfg_kwargs["system_instruction"] = system_instruction
            if json_mode:
                cfg_kwargs["response_mime_type"] = "application/json"

            for sdk_model in candidate_models:
                try:
                    resp = client.models.generate_content(
                        model=sdk_model,
                        contents=contents,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    )
                    text = (resp.text or "").strip()
                    if text:
                        self._discovered_model = sdk_model
                        return text
                except Exception as sdk_exc:
                    err_str = str(sdk_exc)
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        self._dead_models.add(sdk_model)
                    elif "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                        self._mark_rate_limited(sdk_model)
                    logger.warning("Gemini SDK (%s) failed: %s", sdk_model, sdk_exc)
        except ImportError:
            pass

        body: dict[str, Any] = {"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.15}}
        if system_instruction:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"

        last_err: Exception | None = None
        tried: set[str] = set()
        queue_models = [m for m in candidate_models if self._is_model_available(m)]
        discovered_already = False
        if not queue_models:
            discovered_already = True
            queue_models = [
                dm
                for dm in self._discover_generate_models(api_key, timeout)
                if self._is_model_available(dm)
            ]

        while queue_models and len(tried) < 5:
            active_model = queue_models.pop(0)
            if active_model in tried or not self._is_model_available(active_model):
                continue
            tried.add(active_model)
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{active_model}:generateContent?key={api_key}"
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "DEX-Assistant/1.0"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                candidates = data.get("candidates", [])
                if not candidates:
                    raise RuntimeError("Gemini returned no candidates.")
                out_parts = candidates[0].get("content", {}).get("parts", [])
                text = " ".join(p.get("text", "") for p in out_parts).strip()
                if text:
                    self._discovered_model = active_model
                return text
            except urllib.error.HTTPError as exc:
                last_err = exc
                logger.warning("Gemini request (%s) failed: %s", active_model, exc)
                if exc.code == 404:
                    self._dead_models.add(active_model)
                    if not discovered_already:
                        discovered_already = True
                        for dm in self._discover_generate_models(api_key, timeout):
                            if dm not in tried and self._is_model_available(dm):
                                queue_models.append(dm)
                elif exc.code == 429:
                    self._mark_rate_limited(active_model, self._parse_retry_after(exc))
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, RuntimeError) as exc:
                last_err = exc
                logger.warning("Gemini request (%s) failed: %s", active_model, exc)
        if last_err is None and self._rate_limited_until:
            raise RuntimeError("Gemini API rate-limited (429); cooldown active.")
        raise RuntimeError(f"Gemini API unavailable: {last_err}")
