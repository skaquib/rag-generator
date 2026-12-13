"""Vector backends: tenant isolation and round trips.

Qdrant runs in-process (":memory:"). pgvector runs against a real Postgres when
RAG_TEST_PGVECTOR_DSN is set (CI starts a pgvector service). Azure AI Search is tested with a
fake client because there is no live index in this repo's test environment.
"""

import os
import uuid

import numpy as np
import pytest

from rag_generator.vectorstores import VectorRecord
from rag_generator.vectorstores.azure_search_store import AzureSearchStore, odata_literal
from rag_generator.vectorstores.qdrant_store import QdrantStore


def _unit(seed: int, dim: int = 8) -> list[float]:
    v = np.random.default_rng(seed).normal(size=dim).astype("float32")
    return (v / np.linalg.norm(v)).tolist()


def _records(prefix: str, n: int = 5, dim: int = 8):
    return [VectorRecord(f"{prefix}-{i}", "doc.md", _unit(hash((prefix, i)) % 10_000, dim)) for i in range(n)]


def _qdrant():
    from qdrant_client import QdrantClient

    return QdrantStore(client=QdrantClient(":memory:"), collection=f"t_{uuid.uuid4().hex[:8]}")


def test_qdrant_round_trip_and_ranking():
    store = _qdrant()
    recs = _records("a")
    store.replace("acme", "hr", 8, recs)
    hits = store.query("acme", "hr", recs[2].vector, k=3)
    assert hits[0][0] == "a-2"
    assert hits[0][1] == pytest.approx(1.0, abs=1e-3)


def test_qdrant_tenants_never_see_each_other():
    store = _qdrant()
    store.replace("acme", "hr", 8, _records("acme"))
    store.replace("globex", "hr", 8, _records("globex"))
    hits = store.query("acme", "hr", _unit(1), k=10)
    assert hits and all(cid.startswith("acme") for cid, _ in hits)


def test_qdrant_knowledge_bases_isolated_within_tenant():
    store = _qdrant()
    store.replace("acme", "hr", 8, _records("hr"))
    store.replace("acme", "ops", 8, _records("ops"))
    assert all(cid.startswith("ops") for cid, _ in store.query("acme", "ops", _unit(2), k=10))
    store.drop("acme", "ops")
    assert store.query("acme", "ops", _unit(2), k=10) == []
    assert store.query("acme", "hr", _unit(2), k=10)


def test_qdrant_replace_is_idempotent():
    store = _qdrant()
    store.replace("acme", "hr", 8, _records("x", n=4))
    store.replace("acme", "hr", 8, _records("x", n=4))
    assert len(store.query("acme", "hr", _unit(3), k=50)) == 4


@pytest.mark.skipif(not os.getenv("RAG_TEST_PGVECTOR_DSN"), reason="set RAG_TEST_PGVECTOR_DSN to run")
def test_pgvector_round_trip_and_tenant_isolation():
    from rag_generator.vectorstores.pgvector_store import PgVectorStore

    table = f"t_{uuid.uuid4().hex[:8]}"
    store = PgVectorStore(os.environ["RAG_TEST_PGVECTOR_DSN"], table=table)
    try:
        store.replace("acme", "hr", 8, _records("acme"))
        store.replace("globex", "hr", 8, _records("globex"))
        hits = store.query("acme", "hr", _unit(4), k=10)
        assert hits and all(cid.startswith("acme") for cid, _ in hits)
        top = store.query("globex", "hr", _records("globex")[1].vector, k=1)
        assert top[0][0] == "globex-1"
        store.drop("acme", "hr")
        assert store.query("acme", "hr", _unit(4), k=10) == []
    finally:
        store.close()


class _FakeSearch:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.uploads: list[dict] = []
        self.last_filter = None
        self.closed = False

    def search(self, search_text=None, filter=None, select=None, top=None, vector_queries=None, **_):
        self.last_filter = filter
        if vector_queries is None:  # namespace listing for deletes
            return [
                {"id": k}
                for k, d in self.docs.items()
                if filter and d["tenant_id"] in filter and d["kb"] in filter
            ]
        rows = [{"chunk_id": d["chunk_id"], "@search.score": 0.9} for d in self.docs.values()]
        return rows[: top or 10]

    def upload_documents(self, documents):
        for d in documents:
            self.docs[d["id"]] = d
        self.uploads.extend(documents)

    def delete_documents(self, documents):
        for d in documents:
            self.docs.pop(d["id"], None)


class _FakeIndex:
    def __init__(self):
        self.created = []

    def list_index_names(self):
        return []

    def create_index(self, index):
        self.created.append(index.name)


def test_azure_store_filters_and_score_scale():
    search, index = _FakeSearch(), _FakeIndex()
    store = AzureSearchStore(search_client=search, index_client=index)
    store.replace("acme", "hr", 384, [VectorRecord("c-1", "hr.md", [0.1] * 384)])
    assert index.created == ["rag-chunks"]
    assert search.uploads[0]["tenant_id"] == "acme"
    hits = store.query("acme", "hr", [0.1] * 384, k=3)
    assert "tenant_id eq 'acme' and kb eq 'hr'" in search.last_filter
    assert hits[0][1] == pytest.approx(0.8)  # (1 + cos)/2 = 0.9 maps back to cosine 0.8


def test_odata_literal_escapes_quotes():
    assert odata_literal("o'brien") == "'o''brien'"
