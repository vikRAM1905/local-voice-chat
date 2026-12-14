"""Ollama (local) + Groq (cloud fallback) chat streaming."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from app.config import Settings


class LLMService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._mode: str = "offline"  # local | cloud | offline

    @property
    def mode(self) -> str:
        return self._mode

    async def health(self) -> dict[str, Any]:
        ollama_ok = await self._ollama_alive()
        groq_ok = bool(self.settings.groq_api_key)
        if ollama_ok:
            self._mode = "local"
        elif groq_ok:
            self._mode = "cloud"
        else:
            self._mode = "offline"
        return {
            "mode": self._mode,
            "ollama": ollama_ok,
            "groq_configured": groq_ok,
            "model": (
                self.settings.active_ollama_model()
                if self._mode == "local"
                else self.settings.groq_model
                if self._mode == "cloud"
                else None
            ),
        }

    async def _ollama_alive(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.get(f"{self.settings.ollama_url}/api/tags")
                return r.status_code == 200
        except Exception:
            return False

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
        payload = {
            "model": self.settings.active_ollama_model(),
            "messages": messages,
            "stream": True,
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                "POST",
                f"{self.settings.ollama_url}/api/chat",
                json=payload,
            ) as response:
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
            "temperature": 0.7,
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
