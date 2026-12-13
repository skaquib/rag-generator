import json

import httpx
import pytest
from pydantic import BaseModel, Field

from rag_generator.generator import Generator
from rag_generator.knowledge_base import KnowledgeBase
from rag_generator.llm import LLMError, complete_structured
from rag_generator.llm.ollama import OllamaChat
from rag_generator.llm.openai_compat import OpenAICompatibleChat


def _mock(handler):
    return httpx.MockTransport(handler)


def test_ollama_request_shape_and_answer():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": " Answer [1] "}})

    chat = OllamaChat("http://ollama:11434/", "llama3.1:8b", transport=_mock(handler))
    out = chat.complete("sys", [{"role": "user", "content": "hi"}], max_tokens=50)
    assert out == "Answer [1]"
    assert seen["url"] == "http://ollama:11434/api/chat"
    assert seen["body"]["stream"] is False and seen["body"]["model"] == "llama3.1:8b"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}


def test_openai_compatible_sends_bearer_token():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    chat = OpenAICompatibleChat("https://vllm.internal/v1", "llama", "tok", transport=_mock(handler))
    assert chat.complete("s", [{"role": "user", "content": "q"}]) == "ok"
    assert seen["auth"] == "Bearer tok"


def test_provider_errors_become_llm_error_without_leaking_body():
    def handler(request):
        return httpx.Response(500, text="secret internal stack trace")

    chat = OllamaChat("http://x", "m", transport=_mock(handler))
    with pytest.raises(LLMError) as exc:
        chat.complete("s", [{"role": "user", "content": "q"}])
    assert "secret" not in str(exc.value)


class Route(BaseModel):
    intent: str = Field(pattern="^(knowledge|order_status|refund)$")
    order_id: str | None = None


class _Scripted:
    name = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def complete(self, system, messages, **_):
        self.calls += 1
        return self.replies.pop(0)


def test_structured_output_validates_and_repairs_once():
    client = _Scripted(["not json at all", '{"intent": "refund", "order_id": "A-1"}'])
    out = complete_structured(client, Route, "classify", "I want my money back for order A-1")
    assert out.intent == "refund" and out.order_id == "A-1"
    assert client.calls == 2


def test_structured_output_rejects_invalid_values():
    client = _Scripted(['{"intent": "delete_everything"}', '{"intent": "delete_everything"}'])
    with pytest.raises(LLMError):
        complete_structured(client, Route, "classify", "x")


def test_generator_uses_provider_and_falls_back_on_failure(samples):
    class Boom:
        name = "boom"

        def complete(self, *a, **k):
            raise LLMError("down")

    hr = KnowledgeBase("hr", dense=False, generator=Generator(use_llm=False))
    hr.add_documents(list((samples / "hr_handbook").iterdir()))
    ans = KnowledgeBase("hr", dense=False, generator=Generator(chat=Boom())).ask("How many leave days carry over?")
    assert ans.mode == "extractive-fallback"
    assert "[1]" in ans.text

    class Good:
        name = "good"

        def complete(self, *a, **k):
            return "Up to 5 days [1]."

    ans = KnowledgeBase("hr", dense=False, generator=Generator(chat=Good())).ask("How many leave days carry over?")
    assert ans.mode == "llm:good" and ans.text == "Up to 5 days [1]."
