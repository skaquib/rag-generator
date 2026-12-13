from __future__ import annotations

from typing import Protocol, runtime_checkable


class LLMError(RuntimeError):
    """A model call failed. Messages never include credentials or raw response bodies."""


@runtime_checkable
class ChatClient(Protocol):
    name: str

    def complete(self, system: str, messages: list[dict], *, max_tokens: int = 1024,
                 temperature: float = 0.0) -> str: ...
