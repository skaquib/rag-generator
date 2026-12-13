"""Prometheus metrics and structured request logs."""

from __future__ import annotations

import json
import logging
import time
import uuid

from prometheus_client import Counter, Histogram

ASKS = Counter("rag_asks_total", "Questions answered", ["tenant", "mode"])
ASK_LATENCY = Histogram(
    "rag_ask_latency_seconds", "End-to-end latency of /ask", buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8)
)
INGESTED_DOCS = Counter("rag_documents_ingested_total", "Documents added to a knowledge base", ["tenant"])
RATE_LIMITED = Counter("rag_rate_limited_total", "Requests rejected by the rate limiter", ["tenant"])

log = logging.getLogger("rag_generator")


def new_request_id() -> str:
    return uuid.uuid4().hex


def log_event(event: str, **fields) -> None:
    """One JSON object per line, so log shippers (Fluent Bit, CloudWatch, Azure Monitor) can parse it."""
    record = {"ts": round(time.time(), 3), "event": event, **fields}
    log.info(json.dumps(record, default=str))
