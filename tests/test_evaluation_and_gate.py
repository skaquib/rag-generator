from pathlib import Path

from rag_generator.evaluation import run_eval
from rag_generator.generator import Generator
from rag_generator.knowledge_base import KnowledgeBase

GOLDEN = Path(__file__).resolve().parents[1] / "evaluation" / "golden_sample_docs.json"


def _build(samples):
    hr = KnowledgeBase("hr", dense=False, generator=Generator(use_llm=False))
    hr.add_documents(list((samples / "hr_handbook").iterdir()))
    manual = KnowledgeBase("manual", dense=False, generator=Generator(use_llm=False))
    manual.add_documents(list((samples / "product_manual").iterdir()))


def test_gate_refuses_questions_that_share_only_one_word(samples):
    _build(samples)
    hr = KnowledgeBase("hr", dense=False)
    assert hr.search("What is the company policy on hiring pets?") == []
    assert hr.search("Who wrote the theory of relativity about policy?") == []


def test_gate_keeps_real_questions(samples):
    _build(samples)
    hr = KnowledgeBase("hr", dense=False)
    assert hr.search("How many leave days carry over?")
    manual = KnowledgeBase("manual", dense=False)
    assert manual.search("What does error E2 mean?")


def test_eval_metrics_on_golden_set(samples):
    _build(samples)
    report = run_eval(GOLDEN)
    d = report.as_dict()
    assert d["cases"] == 9
    assert d["recall_at_k"] == 1.0  # every answerable question finds its source document
    assert d["refusal_accuracy"] == 1.0  # every unanswerable question is refused
    assert d["mrr"] > 0.8
