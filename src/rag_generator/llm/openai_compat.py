"""OpenAI-compatible adapter: vLLM, Azure OpenAI (via its /openai/v1 endpoint), LiteLLM, and similar."""

from __future__ import annotations

import httpx

from .base import LLMError


class OpenAICompatibleChat:
    name = "openai_compatible"

    def __init__(self, base_url: str, model: str, api_key: str | None = None, *,
                 timeout: float = 120.0, transport=None) -> None:
        self._base = base_url.rstrip("/")
        self._model = model
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(timeout=timeout, headers=headers, transport=transport)

    def complete(self, system: str, messages: list[dict], *, max_tokens: int = 1024, temperature: float = 0.0) -> str:
        payload = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *messages],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            r = self._client.post(f"{self._base}/chat/completions", json=payload)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError("OpenAI-compatible request failed") from exc
