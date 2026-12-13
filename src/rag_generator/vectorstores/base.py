"""The contract every dense-vector backend implements.

A namespace is one knowledge base for one tenant. Every operation takes (tenant, kb) and every
backend must filter on both, so one tenant's vectors can never be returned for another tenant.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class VectorRecord:
    chunk_id: str  # stable id of the chunk inside its knowledge base
    source: str  # document name, kept so backends can delete by document
    vector: Sequence[float]  # L2-normalised embedding


@runtime_checkable
class VectorStore(Protocol):
    name: str

    def replace(self, tenant: str, kb: str, dim: int, records: list[VectorRecord]) -> None:
        """Make the namespace contain exactly `records` (full rebuild of one knowledge base)."""

    def query(self, tenant: str, kb: str, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
        """Return up to k (chunk_id, cosine similarity) pairs, best first, for this namespace only."""

    def drop(self, tenant: str, kb: str) -> None:
        """Remove every vector in the namespace."""

    def close(self) -> None:
        """Release connections, if any."""


class VectorStoreError(RuntimeError):
    """Raised when a backend is misconfigured or unreachable. Carries no secrets."""
