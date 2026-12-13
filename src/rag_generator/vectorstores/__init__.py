"""Pluggable dense-vector backends. Select one with RAG_VECTOR_BACKEND (numpy is the default)."""

from __future__ import annotations

from pathlib import Path

from ..config import Settings, get_settings
from .base import VectorRecord, VectorStore, VectorStoreError

__all__ = ["VectorRecord", "VectorStore", "VectorStoreError", "build_vector_store"]


def build_vector_store(settings: Settings | None = None) -> VectorStore | None:
    """Return the configured remote backend, or None when the built-in numpy index should be used."""
    s = settings or get_settings()
    if s.vector_backend == "numpy":
        return None
    if s.vector_backend == "faiss":
        from .faiss_store import FaissStore

        return FaissStore(Path(s.faiss_dir))
    if s.vector_backend == "pgvector":
        from .pgvector_store import PgVectorStore

        if not s.pgvector_dsn:
            raise VectorStoreError("RAG_PGVECTOR_DSN is required for the pgvector backend")
        return PgVectorStore(s.pgvector_dsn)
    if s.vector_backend == "qdrant":
        from .qdrant_store import QdrantStore

        key = s.qdrant_api_key.get_secret_value() if s.qdrant_api_key else None
        return QdrantStore(url=s.qdrant_url, api_key=key)
    if s.vector_backend == "azure_search":
        from .azure_search_store import AzureSearchStore

        key = s.azure_search_key.get_secret_value() if s.azure_search_key else None
        return AzureSearchStore(s.azure_search_endpoint, key, s.azure_search_index)
    raise VectorStoreError(f"Unknown vector backend: {s.vector_backend}")
