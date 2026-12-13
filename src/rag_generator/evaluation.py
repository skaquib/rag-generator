"""Offline retrieval evaluation. Reports recall@k, mean reciprocal rank and refusal accuracy.

A golden-set item says which knowledge base to query, the question, the document that should
supply the answer (or null), and whether the system should answer at all. The numbers printed by
`python -m rag_generator eval` are measured on the golden set you run, nothing else.
"""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .knowledge_base import KnowledgeBase


@dataclass
class CaseResult:
    kb: str
    question: str
    should_answer: bool
    expected_source: str | None
    answered: bool
    rank: int | None  # 1-based rank of the expected source among retrieved passages
    latency_ms: float


@dataclass
class Report:
    cases: list[CaseResult]
    recall_at_k: float
    mrr: float
    refusal_accuracy: float
    p50_latency_ms: float
    k: int

    def as_dict(self) -> dict:
        return {
            "k": self.k,
            "cases": len(self.cases),
            "recall_at_k": round(self.recall_at_k, 3),
            "mrr": round(self.mrr, 3),
            "refusal_accuracy": round(self.refusal_accuracy, 3),
            "p50_latency_ms": round(self.p50_latency_ms, 2),
            "details": [asdict(c) for c in self.cases],
        }


def run_eval(golden_path: Path, tenant: str = "default", k: int = 5) -> Report:
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    kbs: dict[str, KnowledgeBase] = {}
    results: list[CaseResult] = []
    for item in golden:
        kb = kbs.setdefault(item["kb"], KnowledgeBase(item["kb"], tenant=tenant, dense=False))
        started = time.perf_counter()
        hits = kb.search(item["question"], k=k)
        latency = (time.perf_counter() - started) * 1000
        sources = [h.chunk.source for h in hits]
        expected = item.get("expected_source")
        rank = sources.index(expected) + 1 if expected in sources else None
        results.append(CaseResult(item["kb"], item["question"], item["should_answer"], expected,
                                  answered=bool(hits), rank=rank, latency_ms=latency))

    answerable = [r for r in results if r.should_answer]
    recall = sum(1 for r in answerable if r.rank is not None) / len(answerable) if answerable else 0.0
    mrr = sum((1 / r.rank) if r.rank else 0.0 for r in answerable) / len(answerable) if answerable else 0.0
    # A refusal is correct when the system answered nothing for an unanswerable question,
    # and a question is answered correctly when it returned passages for an answerable one.
    correct = sum(1 for r in results if r.answered == r.should_answer)
    refusal_acc = correct / len(results) if results else 0.0
    p50 = statistics.median(r.latency_ms for r in results) if results else 0.0
    return Report(results, recall, mrr, refusal_acc, p50, k)
