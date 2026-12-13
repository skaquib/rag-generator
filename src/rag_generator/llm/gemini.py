"""Google Gemini adapter using the official google-genai SDK (optional extra: gemini).

The SDK is imported lazily, so the core package does not depend on it. Errors are reduced to
LLMError without the request body or credentials.
"""

from __future__ import annotations

from .base import LLMError


class GeminiChat:
    name = "gemini"

    def __init__(self, model: str, api_key: str, *, client=None) -> None:
        self._model = model
        if client is None:
            try:
                from google import genai
            except ImportError as exc:
                raise LLMError("install the google-genai package to use the gemini provider") from exc
            client = genai.Client(api_key=api_key)
        self._client = client

    def complete(self, system: str, messages: list[dict], *, max_tokens: int = 1024, temperature: float = 0.0) -> str:
        from google.genai import types

        contents = [
            types.Content(role="model" if m["role"] == "assistant" else "user",
                          parts=[types.Part(text=m["content"])])
            for m in messages
        ]
        config = types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_tokens, temperature=temperature
        )
        try:
            resp = self._client.models.generate_content(model=self._model, contents=contents, config=config)
        except Exception as exc:  # SDK raises several error types; none may leak details
            raise LLMError("Gemini request failed") from exc
        text = (getattr(resp, "text", None) or "").strip()
        if not text:
            raise LLMError("Gemini returned no text")
        return text
