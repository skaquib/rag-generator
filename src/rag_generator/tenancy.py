"""Tenant resolution. Each tenant has its own API key; only the SHA-256 digest of each key is stored.

Configuration (RAG_TENANT_KEYS): {"acme": "<sha256 hex of acme's key>", "globex": "<...>"}
Create a digest with:  python -m rag_generator hash-key "<the key>"

Legacy single-key mode (RAG_API_KEY) maps to the "default" tenant.
When no keys are configured and RAG_ALLOW_ANONYMOUS is true (local development only), requests
resolve to "default". Production deployments must set RAG_ALLOW_ANONYMOUS=false.
"""

from __future__ import annotations

import hashlib
import hmac

from .config import get_settings
from .knowledge_base import DEFAULT_TENANT


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def resolve_tenant(provided: str | None) -> str | None:
    """Return the tenant id for an API key, or None if the key is missing or unknown.

    Every configured digest is compared, even after a match, so timing does not reveal which
    tenant matched.
    """
    s = get_settings()
    hashes = s.tenant_key_hashes()
    if not hashes and s.legacy_api_key is None:
        return DEFAULT_TENANT if s.allow_anonymous else None
    if not provided:
        return None
    digest = hash_key(provided)
    matched: str | None = None
    for tenant, expected in hashes.items():
        if hmac.compare_digest(digest, expected):
            matched = tenant
    if matched is None and s.legacy_api_key is not None:
        if hmac.compare_digest(provided.encode(), s.legacy_api_key.get_secret_value().encode()):
            matched = DEFAULT_TENANT
    return matched
