"""FAISS store (persisted, tenant-scoped) and the Gemini adapter (SDK replaced by a fake client)."""

import pytest

from rag_generator.llm.base import LLMError
from rag_generator.llm.gemini import GeminiChat
from rag_generator.vectorstores import VectorRecord, VectorStoreError
from rag_generator.vectorstores.faiss_store import FaissStore


def _unit(seed: int, dim: int = 8):
    import numpy as np

    v = np.random.default_rng(seed).normal(size=dim).astype("float32")
    return (v / np.linalg.norm(v)).tolist()


def test_faiss_round_trip_ranking_and_persistence(tmp_path):
    store = FaissStore(tmp_path)
    recs = [VectorRecord(f"c-{i}", "doc.md", _unit(i)) for i in range(5)]
    store.replace("acme", "hr", 8, recs)
    assert store.query("acme", "hr", recs[3].vector, k=2)[0][0] == "c-3"

    fresh = FaissStore(tmp_path)  # new process: reads the index back from disk
    assert fresh.query("acme", "hr", recs[3].vector, k=1)[0][0] == "c-3"


def test_faiss_tenants_and_knowledge_bases_are_separate(tmp_path):
    store = FaissStore(tmp_path)
    store.replace("acme", "hr", 8, [VectorRecord("acme-1", "a.md", _unit(1))])
    store.replace("globex", "hr", 8, [VectorRecord("globex-1", "g.md", _unit(2))])
    assert all(cid.startswith("acme") for cid, _ in store.query("acme", "hr", _unit(9), k=5))
    assert store.query("acme", "ops", _unit(9), k=5) == []


def test_faiss_drop_removes_the_namespace(tmp_path):
    store = FaissStore(tmp_path)
    store.replace("acme", "hr", 8, [VectorRecord("a", "a.md", _unit(1))])
    store.drop("acme", "hr")
    assert store.query("acme", "hr", _unit(1), k=3) == []
    assert not FaissStore(tmp_path).query("acme", "hr", _unit(1), k=3)


def test_faiss_rejects_unsafe_names(tmp_path):
    store = FaissStore(tmp_path)
    with pytest.raises(VectorStoreError):
        store.replace("../escape", "hr", 8, [])


class _FakeModels:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text, error, []

    def generate_content(self, *, model, contents, config):
        self.calls.append((model, contents, config))
        if self.error:
            raise self.error

        class R:
            pass

        r = R()
        r.text = self.text
        return r


class _FakeClient:
    def __init__(self, models):
        self.models = models


def test_gemini_returns_text_and_maps_roles():
    models = _FakeModels(text="  Refunds take five days.  ")
    chat = GeminiChat("gemini-test", "unused", client=_FakeClient(models))
    out = chat.complete("be brief", [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}])
    assert out == "Refunds take five days."
    model, contents, config = models.calls[0]
    assert model == "gemini-test"
    assert [c.role for c in contents] == ["user", "model"]
    assert config.system_instruction == "be brief"


def test_gemini_errors_do_not_leak_the_provider_message():
    models = _FakeModels(error=RuntimeError("quota for key AIza-secret-123 exceeded"))
    chat = GeminiChat("gemini-test", "unused", client=_FakeClient(models))
    with pytest.raises(LLMError) as exc:
        chat.complete("s", [{"role": "user", "content": "q"}])
    assert "AIza" not in str(exc.value)


def test_gemini_empty_response_is_an_error():
    chat = GeminiChat("gemini-test", "unused", client=_FakeClient(_FakeModels(text="  ")))
    with pytest.raises(LLMError):
        chat.complete("s", [{"role": "user", "content": "q"}])


def test_faiss_backend_selected_by_settings(tmp_path, monkeypatch):
    from rag_generator.config import get_settings, reset_settings_cache
    from rag_generator.vectorstores import build_vector_store

    monkeypatch.setenv("RAG_VECTOR_BACKEND", "faiss")
    monkeypatch.setenv("RAG_FAISS_DIR", str(tmp_path))
    reset_settings_cache()
    try:
        assert isinstance(build_vector_store(get_settings()), FaissStore)
    finally:
        reset_settings_cache()
