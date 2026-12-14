"""Ollama (local) + Groq (cloud fallback) chat streaming."""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator

import httpx

from app.config import Settings

logger = logging.getLogger("local-voice-chat.llm")


class LLMService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._mode: str = "offline"  # local | cloud | offline
        self._installed: set[str] = set()
        self._resolved_model: str | None = None

    @property
    def mode(self) -> str:
        return self._mode

    async def health(self) -> dict[str, Any]:
        ollama_ok = await self._refresh_installed()
        groq_ok = bool(self.settings.groq_api_key)
        model = self.resolve_model() if ollama_ok else None
        if ollama_ok and model:
            self._mode = "local"
        elif groq_ok:
            self._mode = "cloud"
            model = self.settings.groq_model
        else:
            self._mode = "offline"
            model = None
        self._resolved_model = model
        return {
            "mode": self._mode,
            "ollama": ollama_ok,
            "groq_configured": groq_ok,
            "model": model,
            "installed_models": sorted(self._installed),
        }

    def resolve_model(self) -> str:
        """Pick the best installed model for the active language/preset."""
        preferred = self.settings.active_ollama_model()
        fallbacks = self._fallback_chain()
        chain = [preferred, *[m for m in fallbacks if m != preferred]]
        for name in chain:
            if self._model_available(name):
                if name != preferred:
                    logger.info("Using fallback model %s (wanted %s)", name, preferred)
                return name
        # Last resort: any installed tag
        if self._installed:
            any_model = sorted(self._installed)[0]
            logger.warning("No preferred model installed; using %s", any_model)
            return any_model
        return preferred

    def _fallback_chain(self) -> list[str]:
        s = self.settings
        if s.language == "ta":
            # Prefer Indic-capable models first for Tamil
            return [
                s.ollama_tamil_model,
                s.ollama_quality_model,
                s.ollama_model,
                s.ollama_fast_model,
            ]
        if s.preset == "quality":
            return [s.ollama_quality_model, s.ollama_model, s.ollama_fast_model]
        if s.preset == "fast":
            return [s.ollama_fast_model, s.ollama_model, s.ollama_quality_model]
        return [s.ollama_model, s.ollama_quality_model, s.ollama_fast_model]

    def _model_available(self, name: str) -> bool:
        if not name:
            return False
        if name in self._installed:
            return True
        # Accept "foo" when installed as "foo:latest" (and vice versa)
        if ":" not in name:
            return f"{name}:latest" in self._installed
        if name.endswith(":latest"):
            return name.rsplit(":", 1)[0] in self._installed
        return False

    async def _refresh_installed(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{self.settings.ollama_url}/api/tags")
                if r.status_code != 200:
                    return False
                tags = (r.json() or {}).get("models") or []
                self._installed = {
                    str(t.get("name") or "").strip()
                    for t in tags
                    if t.get("name")
                }
                return True
        except Exception:
            self._installed = set()
            return False

    async def _ollama_alive(self) -> bool:
        return await self._refresh_installed()

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
    ) -> AsyncIterator[str]:
        """Yield assistant text tokens. Prefers Ollama; falls back to Groq."""
        if await self._ollama_alive():
            self._mode = "local"
            async for token in self._ollama_stream(messages):
                yield token
            return

        if self.settings.groq_api_key:
            self._mode = "cloud"
            async for token in self._groq_stream(messages):
                yield token
            return

        self._mode = "offline"
        raise RuntimeError(
            "No LLM available. Start Ollama or set GROQ_API_KEY for cloud fallback."
        )

    async def _ollama_stream(
        self, messages: list[dict[str, str]]
    ) -> AsyncIterator[str]:
        model = self.resolve_model()
        self._resolved_model = model
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "options": {
                "temperature": float(self.settings.temperature),
                "num_predict": int(self.settings.max_tokens),
            },
        }
        async with httpx.AsyncClient(timeout=180.0) as client:
            async with client.stream(
                "POST",
                f"{self.settings.ollama_url}/api/chat",
                json=payload,
            ) as response:
                if response.status_code == 404:
                    # Model vanished mid-flight — try next fallback once
                    await response.aread()
                    self._installed.discard(model)
                    alt = self.resolve_model()
                    if alt == model:
                        response.raise_for_status()
                    payload["model"] = alt
                    self._resolved_model = alt
                    async with client.stream(
                        "POST",
                        f"{self.settings.ollama_url}/api/chat",
                        json=payload,
                    ) as retry:
                        retry.raise_for_status()
                        async for line in retry.aiter_lines():
                            if not line:
                                continue
                            data = json.loads(line)
                            msg = data.get("message") or {}
                            content = msg.get("content") or ""
                            if content:
                                yield content
                            if data.get("done"):
                                break
                    return
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    msg = data.get("message") or {}
                    content = msg.get("content") or ""
                    if content:
                        yield content
                    if data.get("done"):
                        break

    async def _groq_stream(
        self, messages: list[dict[str, str]]
    ) -> AsyncIterator[str]:
        headers = {
            "Authorization": f"Bearer {self.settings.groq_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.groq_model,
            "messages": messages,
            "stream": True,
            "temperature": float(self.settings.temperature),
            "max_tokens": int(self.settings.max_tokens),
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream(
                "POST",
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    chunk = line[6:].strip()
                    if chunk == "[DONE]":
                        break
                    data = json.loads(chunk)
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content") or ""
                    if content:
                        yield content
