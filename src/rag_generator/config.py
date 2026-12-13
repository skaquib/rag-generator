"""Typed configuration for every backend, read once from environment variables (or a .env file).

All other modules call `get_settings()` instead of reading os.environ directly, so configuration
is validated at startup and easy to override in tests.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- storage ---
    data_dir: Path = Field(default=Path("rag_data"), alias="RAG_DATA_DIR")
    chunk_size: int = Field(default=1000, alias="RAG_CHUNK_SIZE", ge=200, le=8000)
    chunk_overlap: int = Field(default=150, alias="RAG_CHUNK_OVERLAP", ge=0, le=1000)

    # --- vector backend: numpy (files, default) | pgvector | qdrant | azure_search ---
    vector_backend: Literal["numpy", "faiss", "pgvector", "qdrant", "azure_search"] = Field(
        default="numpy", alias="RAG_VECTOR_BACKEND"
    )
    pgvector_dsn: str | None = Field(default=None, alias="RAG_PGVECTOR_DSN")
    qdrant_url: str | None = Field(default=None, alias="RAG_QDRANT_URL")
    qdrant_api_key: SecretStr | None = Field(default=None, alias="RAG_QDRANT_API_KEY")
    azure_search_endpoint: str | None = Field(default=None, alias="RAG_AZURE_SEARCH_ENDPOINT")
    azure_search_key: SecretStr | None = Field(default=None, alias="RAG_AZURE_SEARCH_KEY")
    azure_search_index: str = Field(default="rag-chunks", alias="RAG_AZURE_SEARCH_INDEX")

    # --- generation: anthropic | ollama | openai_compatible (vLLM, Azure OpenAI gateways) ---
    llm_provider: Literal["anthropic", "ollama", "openai_compatible", "gemini", "none"] = Field(
        default="anthropic", alias="RAG_LLM_PROVIDER"
    )
    anthropic_model: str = Field(default="claude-opus-5-5", alias="RAG_MODEL")
    anthropic_effort: str = Field(default="low", alias="RAG_EFFORT")
    ollama_url: str = Field(default="http://localhost:11434", alias="RAG_OLLAMA_URL")
    ollama_model: str = Field(default="llama3.1:8b", alias="RAG_OLLAMA_MODEL")
    openai_base_url: str | None = Field(default=None, alias="RAG_OPENAI_BASE_URL")
    openai_api_key: SecretStr | None = Field(default=None, alias="RAG_OPENAI_API_KEY")
    openai_model: str = Field(default="meta-llama/Llama-3.1-8B-Instruct", alias="RAG_OPENAI_MODEL")
    gemini_api_key: SecretStr | None = Field(default=None, alias="RAG_GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="RAG_GEMINI_MODEL")
    faiss_dir: str = Field(default="rag_data/faiss", alias="RAG_FAISS_DIR")

    # --- security and tenancy ---
    # JSON map of tenant id -> sha256 hex digest of that tenant's API key.
    tenant_keys_json: str | None = Field(default=None, alias="RAG_TENANT_KEYS")
    legacy_api_key: SecretStr | None = Field(default=None, alias="RAG_API_KEY")
    allow_anonymous: bool = Field(default=True, alias="RAG_ALLOW_ANONYMOUS")  # set false in production
    max_upload_mb: float = Field(default=25.0, alias="RAG_MAX_UPLOAD_MB", gt=0)
    max_files: int = Field(default=20, alias="RAG_MAX_FILES", ge=1)
    max_question_chars: int = Field(default=2000, alias="RAG_MAX_QUESTION_CHARS", ge=10)
    rate_limit_per_minute: int = Field(default=120, alias="RAG_RATE_LIMIT_PER_MINUTE", ge=1)

    @field_validator("chunk_overlap")
    @classmethod
    def _overlap_below_size(cls, v: int, info) -> int:  # noqa: ANN001 - pydantic ValidationInfo
        size = info.data.get("chunk_size", 1000)
        if v >= size:
            raise ValueError("RAG_CHUNK_OVERLAP must be smaller than RAG_CHUNK_SIZE")
        return v

    def tenant_key_hashes(self) -> dict[str, str]:
        """Parsed tenant map. Raises ValueError if the JSON is malformed or a digest is not sha256 hex."""
        if not self.tenant_keys_json:
            return {}
        raw = json.loads(self.tenant_keys_json)
        if not isinstance(raw, dict):
            raise ValueError("RAG_TENANT_KEYS must be a JSON object of tenant -> sha256 hex digest")
        for tenant, digest in raw.items():
            if len(str(digest)) != 64 or any(c not in "0123456789abcdef" for c in str(digest).lower()):
                raise ValueError(f"RAG_TENANT_KEYS entry for '{tenant}' is not a sha256 hex digest")
        return {str(t): str(d).lower() for t, d in raw.items()}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
