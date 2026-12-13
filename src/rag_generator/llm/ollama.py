"""Ollama adapter (local Llama, Mistral, Qwen, ...). Uses Ollama's /api/chat endpoint."""

from __future__ import annotations

import httpx

from .base import LLMError


class OllamaChat:
    name = "ollama"

    def __init__(self, base_url: str, model: str, *, timeout: float = 120.0, transport=None) -> None:
        self._base = base_url.rstrip("/")
        self._model = model
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def complete(self, system: str, messages: list[dict], *, max_tokens: int = 1024, temperature: float = 0.0) -> str:
        payload = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *messages],
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        try:
            r = self._client.post(f"{self._base}/api/chat", json=payload)
            r.raise_for_status()
            return r.json()["message"]["content"].strip()
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LLMError("Ollama request failed") from exc
