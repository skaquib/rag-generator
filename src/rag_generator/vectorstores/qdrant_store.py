"""Qdrant backend. One collection; tenant and knowledge base are payload fields with keyword indexes.

Point ids are deterministic UUIDs derived from (tenant, kb, chunk_id), so re-indexing is idempotent.
Pass `client=QdrantClient(":memory:")` to run the same code offline in tests.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from .base import VectorRecord, VectorStoreError

_NAMESPACE = uuid.UUID("6f1d2c1e-9a0b-4d55-8b57-2f4f0c0a7e11")


def _point_id(tenant: str, kb: str, chunk_id: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{tenant}\x1f{kb}\x1f{chunk_id}"))


class QdrantStore:
    name = "qdrant"

    def __init__(self, client=None, *, url: str | None = None, api_key: str | None = None,
                 collection: str = "rag_chunks") -> None:
        if client is None:
            if not url:
                raise VectorStoreError("Qdrant needs RAG_QDRANT_URL or an injected client")
            try:
                from qdrant_client import QdrantClient
            except ImportError as exc:  # pragma: no cover
                raise VectorStoreError("Install qdrant-client to use the Qdrant backend") from exc
            client = QdrantClient(url=url, api_key=api_key)
        self._client = client
        self._collection = collection
        self._ready = False

    def _ensure_collection(self, dim: int) -> None:
        if self._ready:
            return
        from qdrant_client.models import Distance, KeywordIndexParams, PayloadSchemaType, VectorParams

        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                self._collection, vectors_config=VectorParams(size=dim, distance=Distance.COSINE)
            )
            for field in ("tenant_id", "kb"):
                self._client.create_payload_index(
                    self._collection, field_name=field,
                    field_schema=KeywordIndexParams(type=PayloadSchemaType.KEYWORD, is_tenant=field == "tenant_id"),
                )
        self._ready = True

    @staticmethod
    def _ns_filter(tenant: str, kb: str):
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        return Filter(must=[
            FieldCondition(key="tenant_id", match=MatchValue(value=tenant)),
            FieldCondition(key="kb", match=MatchValue(value=kb)),
        ])

    def replace(self, tenant: str, kb: str, dim: int, records: list[VectorRecord]) -> None:
        from qdrant_client.models import PointStruct

        self._ensure_collection(dim)
        self._client.delete(self._collection, points_selector=self._ns_filter(tenant, kb))
        if records:
            self._client.upsert(
                self._collection,
                points=[
                    PointStruct(
                        id=_point_id(tenant, kb, r.chunk_id),
                        vector=[float(x) for x in r.vector],
                        payload={"tenant_id": tenant, "kb": kb, "chunk_id": r.chunk_id, "source": r.source},
                    )
                    for r in records
                ],
                wait=True,
            )

    def query(self, tenant: str, kb: str, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
        if not self._client.collection_exists(self._collection):
            return []
        res = self._client.query_points(
            self._collection,
            query=[float(x) for x in vector],
            query_filter=self._ns_filter(tenant, kb),
            limit=int(k),
            with_payload=["chunk_id"],
        )
        return [(p.payload["chunk_id"], float(p.score)) for p in res.points]

    def drop(self, tenant: str, kb: str) -> None:
        if self._client.collection_exists(self._collection):
            self._client.delete(self._collection, points_selector=self._ns_filter(tenant, kb))

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            close()
