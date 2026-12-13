"""REST API. Run with:  uvicorn rag_generator.api:app  (or `python -m rag_generator serve`)

Every knowledge-base route resolves the caller's tenant from the X-API-Key header and only touches
that tenant's knowledge bases.
"""

from __future__ import annotations

import time

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, Security, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from . import __version__
from .config import get_settings
from .knowledge_base import KnowledgeBase, list_knowledge_bases
from .observability import (
    ASK_LATENCY,
    ASKS,
    INGESTED_DOCS,
    RATE_LIMITED,
    log_event,
    new_request_id,
)
from .ratelimit import RateLimiter
from .security import UploadError, staged_uploads, validate_question
from .tenancy import resolve_tenant

app = FastAPI(
    title="RAG Generator",
    version=__version__,
    description="Upload documents to create a knowledge base, then ask grounded questions.",
)

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_limiter = RateLimiter(get_settings().rate_limit_per_minute)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or new_request_id()
    started = time.perf_counter()
    response: Response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    log_event(
        "http_request",
        request_id=request_id,
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return response


def current_tenant(key: str | None = Security(_api_key_header)) -> str:
    tenant = resolve_tenant(key)
    if tenant is None:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    if not _limiter.allow(tenant):
        RATE_LIMITED.labels(tenant=tenant).inc()
        raise HTTPException(status_code=429, detail="Rate limit exceeded for this tenant")
    return tenant


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    history: list[dict] = Field(default_factory=list, max_length=20)


class Source(BaseModel):
    ref: int
    citation: str
    text: str


class AskResponse(BaseModel):
    answer: str
    mode: str
    sources: list[Source]


def _existing(tenant: str, name: str) -> KnowledgeBase:
    try:
        kb = KnowledgeBase(name, tenant=tenant)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not kb.exists:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb.name}' not found")
    return kb


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/kb")
def list_kbs(tenant: str = Depends(current_tenant)) -> list[dict]:
    return list_knowledge_bases(tenant)


@app.post("/kb/{name}/documents", status_code=201)
async def upload(name: str, files: list[UploadFile] = File(...), tenant: str = Depends(current_tenant)) -> dict:
    """Create the knowledge base if needed and ingest the uploaded files."""
    limit = int(get_settings().max_upload_mb * 1024 * 1024) + 1
    payload = [(f.filename or "upload", await f.read(limit)) for f in files]
    try:
        kb = KnowledgeBase(name, tenant=tenant)
        with staged_uploads(payload) as (paths, names):
            result = kb.add_documents(paths, display_names=names)
    except (UploadError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    INGESTED_DOCS.labels(tenant=tenant).inc(len(result["added"]))
    log_event("documents_ingested", tenant=tenant, kb=kb.name, added=result["added"], skipped=result["skipped"])
    return {"knowledge_base": kb.name, "retrieval": kb.retriever.mode, **result}


@app.post("/kb/{name}/ask", response_model=AskResponse)
def ask(name: str, req: AskRequest, tenant: str = Depends(current_tenant)) -> AskResponse:
    kb = _existing(tenant, name)
    try:
        question = validate_question(req.question)
        history = [{"role": h["role"], "content": str(h["content"])} for h in req.history
                   if h.get("role") in {"user", "assistant"} and "content" in h]
        started = time.perf_counter()
        ans = kb.ask(question, k=req.k, history=history)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    ASK_LATENCY.observe(time.perf_counter() - started)
    ASKS.labels(tenant=tenant, mode=ans.mode).inc()
    log_event("question_answered", tenant=tenant, kb=kb.name, mode=ans.mode, sources=len(ans.sources))
    return AskResponse(
        answer=ans.text,
        mode=ans.mode,
        sources=[Source(ref=n, citation=h.chunk.citation, text=h.chunk.text) for n, h in ans.cited_sources]
        if ans.mode != "no-context" else [],
    )


@app.delete("/kb/{name}/documents/{doc}")
def remove_document(name: str, doc: str, tenant: str = Depends(current_tenant)) -> dict:
    kb = _existing(tenant, name)
    if not kb.remove_document(doc):
        raise HTTPException(status_code=404, detail=f"Document '{doc}' not found")
    return {"removed": doc}


@app.delete("/kb/{name}")
def delete_kb(name: str, tenant: str = Depends(current_tenant)) -> dict:
    _existing(tenant, name).delete()
    return {"deleted": name}


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    # Never leak stack traces or backend details to clients. The request id links the log line.
    request_id = request.headers.get("X-Request-ID", "")
    log_event("unhandled_error", path=request.url.path, error=type(exc).__name__, request_id=request_id)
    return JSONResponse(status_code=500, content={"detail": "Internal error"})

