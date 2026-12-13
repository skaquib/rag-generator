"""Structured output. The model is asked for JSON, and the result must validate against a Pydantic
model before any code acts on it. One repair attempt is made, with the validation error fed back."""

from __future__ import annotations

import json
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .base import ChatClient, LLMError

T = TypeVar("T", bound=BaseModel)
_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(text: str) -> dict:
    match = _JSON_RE.search(text)
    if not match:
        raise ValueError("no JSON object in model output")
    return json.loads(match.group(0))


def complete_structured(client: ChatClient, schema: type[T], system: str, user: str, *,
                        max_tokens: int = 512) -> T:
    schema_hint = json.dumps(schema.model_json_schema(), separators=(",", ":"))
    instructions = f"{system}\nReply with JSON only, matching this JSON Schema: {schema_hint}"
    messages = [{"role": "user", "content": user}]
    last_error = ""
    for _attempt in range(2):
        raw = client.complete(instructions, messages, max_tokens=max_tokens)
        try:
            return schema.model_validate(_extract_json(raw))
        except (ValueError, ValidationError) as exc:
            last_error = str(exc)[:500]
            messages = [
                {"role": "user", "content": user},
                {"role": "assistant", "content": raw},
                {"role": "user", "content": f"That did not validate: {last_error}. Reply with corrected JSON only."},
            ]
    raise LLMError(f"Model output failed validation after repair: {last_error}")
