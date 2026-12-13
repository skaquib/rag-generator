"""Expose a knowledge base as a LangChain retriever, so it can plug into any LangChain chain or agent."""

from __future__ import annotations

from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict

from ..knowledge_base import KnowledgeBase


class RagGeneratorRetriever(BaseRetriever):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    kb: Any  # KnowledgeBase; typed Any so pydantic does not try to validate the class
    k: int = 5

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        kb: KnowledgeBase = self.kb
        return [
            Document(
                page_content=h.chunk.text,
                metadata={"source": h.chunk.source, "page": h.chunk.page, "chunk_id": h.chunk.id,
                          "score": round(h.score, 5), "coverage": round(h.coverage, 3)},
            )
            for h in kb.search(query, k=self.k)
        ]
