"""Azure AI Search backend: one index with a vector field (HNSW) plus filterable tenant and kb fields.

Every query carries an OData filter on tenant_id and kb. Values are validated slugs and are also
escaped, so a crafted name can't widen the filter.

Status: implemented against the azure-search-documents 11.x API and covered by unit tests with an
injected fake client. It has not been run against a live Azure AI Search service from this repo.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from .base import VectorRecord, VectorStoreError

_NAMESPACE = uuid.UUID("3b9c5d4e-7f21-4a8e-9c10-6d2e8f1a4b77")
_PROFILE = "rag-hnsw-profile"
_ALGORITHM = "rag-hnsw"


def _doc_id(tenant: str, kb: str, chunk_id: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{tenant}\x1f{kb}\x1f{chunk_id}"))


def odata_literal(value: str) -> str:
    """Quote a value for an OData filter (single quotes are doubled)."""
    return "'" + value.replace("'", "''") + "'"


class AzureSearchStore:
    name = "azure_search"

    def __init__(self, endpoint: str | None = None, api_key: str | None = None, index_name: str = "rag-chunks",
                 *, search_client=None, index_client=None) -> None:
        self._index_name = index_name
        self._index_ready = False
        if search_client is not None and index_client is not None:
            self._search = search_client
            self._index = index_client
            return
        if not endpoint or not api_key:
            raise VectorStoreError("Azure AI Search needs RAG_AZURE_SEARCH_ENDPOINT and RAG_AZURE_SEARCH_KEY")
        try:
            from azure.core.credentials import AzureKeyCredential
            from azure.search.documents import SearchClient
            from azure.search.documents.indexes import SearchIndexClient
        except ImportError as exc:  # pragma: no cover
            raise VectorStoreError("Install azure-search-documents to use this backend") from exc
        cred = AzureKeyCredential(api_key)
        self._search = SearchClient(endpoint=endpoint, index_name=index_name, credential=cred)
        self._index = SearchIndexClient(endpoint=endpoint, credential=cred)

    def _ensure_index(self, dim: int) -> None:
        if self._index_ready:
            return
        from azure.search.documents.indexes.models import (
            HnswAlgorithmConfiguration,
            SearchField,
            SearchFieldDataType,
            SearchIndex,
            SimpleField,
            VectorSearch,
            VectorSearchProfile,
        )

        names = {n.name for n in self._index.list_index_names()} if hasattr(self._index, "list_index_names") else set()
        if self._index_name not in names:
            index = SearchIndex(
                name=self._index_name,
                fields=[
                    SimpleField(name="id", type=SearchFieldDataType.String, key=True),
                    SimpleField(name="tenant_id", type=SearchFieldDataType.String, filterable=True),
                    SimpleField(name="kb", type=SearchFieldDataType.String, filterable=True),
                    SimpleField(name="chunk_id", type=SearchFieldDataType.String, filterable=True),
                    SimpleField(name="source", type=SearchFieldDataType.String, filterable=True),
                    SearchField(
                        name="embedding",
                        type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                        searchable=True,
                        vector_search_dimensions=dim,
                        vector_search_profile_name=_PROFILE,
                    ),
                ],
                vector_search=VectorSearch(
                    algorithms=[HnswAlgorithmConfiguration(name=_ALGORITHM)],
                    profiles=[VectorSearchProfile(name=_PROFILE, algorithm_configuration_name=_ALGORITHM)],
                ),
            )
            self._index.create_index(index)
        self._index_ready = True

    def _delete_namespace(self, tenant: str, kb: str) -> None:
        flt = f"tenant_id eq {odata_literal(tenant)} and kb eq {odata_literal(kb)}"
        ids = [d["id"] for d in self._search.search(search_text="*", filter=flt, select=["id"], top=100000)]
        for start in range(0, len(ids), 1000):
            self._search.delete_documents(documents=[{"id": i} for i in ids[start:start + 1000]])

    def replace(self, tenant: str, kb: str, dim: int, records: list[VectorRecord]) -> None:
        self._ensure_index(dim)
        self._delete_namespace(tenant, kb)
        docs = [
            {
                "id": _doc_id(tenant, kb, r.chunk_id),
                "tenant_id": tenant,
                "kb": kb,
                "chunk_id": r.chunk_id,
                "source": r.source,
                "embedding": [float(x) for x in r.vector],
            }
            for r in records
        ]
        for start in range(0, len(docs), 500):
            self._search.upload_documents(documents=docs[start:start + 500])

    def query(self, tenant: str, kb: str, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
        from azure.search.documents.models import VectorizedQuery

        flt = f"tenant_id eq {odata_literal(tenant)} and kb eq {odata_literal(kb)}"
        results = self._search.search(
            search_text=None,
            vector_queries=[VectorizedQuery(vector=[float(x) for x in vector], k_nearest_neighbors=int(k),
                                            fields="embedding")],
            filter=flt,
            select=["chunk_id"],
            top=int(k),
        )
        # Azure reports cosine-based vector scores as (1 + cos) / 2. Convert back so every backend
        # returns the same cosine scale that the relevance gate expects.
        return [(r["chunk_id"], 2.0 * float(r["@search.score"]) - 1.0) for r in results]

    def drop(self, tenant: str, kb: str) -> None:
        self._delete_namespace(tenant, kb)

    def close(self) -> None:
        for client in (self._search, self._index):
            close = getattr(client, "close", None)
            if callable(close):
                close()
