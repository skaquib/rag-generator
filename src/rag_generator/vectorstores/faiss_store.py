"""FAISS vector store: an in-process index per (tenant, kb) namespace, persisted to disk.

FAISS is a library, not a service, so it fits single-node deployments and batch jobs. Each namespace
keeps its own index file under the data directory, which keeps tenants apart by construction.
Vectors are L2-normalised, so the inner-product index returns cosine similarity.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from .base import VectorRecord, VectorStoreError

_SAFE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _check(name: str) -> str:
    if not _SAFE.match(name):
        raise VectorStoreError("invalid tenant or knowledge-base name")
    return name


class FaissStore:
    name = "faiss"

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str], tuple[object, list[str]]] = {}

    def _paths(self, tenant: str, kb: str) -> tuple[Path, Path]:
        base = self._root / _check(tenant) / _check(kb)
        return base / "index.faiss", base / "ids.json"

    def _faiss(self):
        try:
            import faiss
        except ImportError as exc:
            raise VectorStoreError("install the faiss-cpu package to use the faiss backend") from exc
        return faiss

    def replace(self, tenant: str, kb: str, dim: int, records: list[VectorRecord]) -> None:
        faiss = self._faiss()
        index_path, ids_path = self._paths(tenant, kb)
        index_path.parent.mkdir(parents=True, exist_ok=True)
        index = faiss.IndexFlatIP(dim)
        ids: list[str] = []
        if records:
            matrix = np.asarray([r.vector for r in records], dtype="float32")
            index.add(matrix)
            ids = [r.chunk_id for r in records]
        faiss.write_index(index, str(index_path))
        ids_path.write_text(json.dumps(ids), encoding="utf-8")
        with self._lock:
            self._cache[(tenant, kb)] = (index, ids)

    def _load(self, tenant: str, kb: str):
        key = (tenant, kb)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        index_path, ids_path = self._paths(tenant, kb)
        if not index_path.exists():
            return None
        faiss = self._faiss()
        entry = (faiss.read_index(str(index_path)), json.loads(ids_path.read_text(encoding="utf-8")))
        with self._lock:
            self._cache[key] = entry
        return entry

    def query(self, tenant: str, kb: str, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
        loaded = self._load(tenant, kb)
        if loaded is None or loaded[0].ntotal == 0:
            return []
        index, ids = loaded
        q = np.asarray([vector], dtype="float32")
        scores, positions = index.search(q, min(k, index.ntotal))
        return [(ids[p], float(s)) for s, p in zip(scores[0], positions[0], strict=False) if p >= 0]

    def drop(self, tenant: str, kb: str) -> None:
        index_path, ids_path = self._paths(tenant, kb)
        for p in (index_path, ids_path):
            if p.exists():
                p.unlink()
        with self._lock:
            self._cache.pop((tenant, kb), None)

    def close(self) -> None:
        with self._lock:
            self._cache.clear()
