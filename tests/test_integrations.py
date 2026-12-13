import pytest

from rag_generator.generator import Generator
from rag_generator.integrations.ocr import OCRUnavailable, ocr_image_bytes
from rag_generator.integrations.snowflake_source import load_from_snowflake, pages_from_rows
from rag_generator.knowledge_base import KnowledgeBase


def test_langchain_retriever_returns_documents_with_provenance(samples):
    from rag_generator.integrations.langchain_adapter import RagGeneratorRetriever

    kb = KnowledgeBase("manual", dense=False, generator=Generator(use_llm=False))
    kb.add_documents(list((samples / "product_manual").iterdir()))
    retriever = RagGeneratorRetriever(kb=kb, k=3)
    docs = retriever.invoke("What does error E2 mean?")
    assert docs and docs[0].metadata["source"] == "nimbus_x2_manual.md"
    assert "score" in docs[0].metadata and "chunk_id" in docs[0].metadata


def test_snowflake_rows_become_pages_and_skip_blanks():
    cols = ["doc_id", "body", "title"]
    rows = [("d1", "Warranty is two years.", "Manual"), ("d2", "   ", "Empty"), ("d3", None, "Null")]
    pages = pages_from_rows(cols, rows, text_column="body", source_column="title")
    assert [p.source for p in pages] == ["Manual"]


def test_snowflake_missing_column_is_a_clear_error():
    with pytest.raises(ValueError):
        pages_from_rows(["a"], [("x",)], text_column="body", source_column="title")


class _Cursor:
    description = [("DOC_ID",), ("BODY",), ("TITLE",)]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q):
        self.q = q

    def fetchall(self):
        return [("d1", "Refunds take 5 days.", "Policy")]


class _Conn:
    def cursor(self):
        return _Cursor()


def test_snowflake_loader_uses_lowercased_columns():
    pages = load_from_snowflake(_Conn(), "select 1", text_column="body", source_column="title")
    assert pages[0].text == "Refunds take 5 days." and pages[0].source == "Policy"


def test_ocr_reports_missing_tesseract_cleanly():
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        with pytest.raises(OCRUnavailable):
            ocr_image_bytes(b"not-an-image")
