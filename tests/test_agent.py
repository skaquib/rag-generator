from decimal import Decimal

import pytest
from langgraph.types import Command

from rag_generator.agent import OrderStatus, RefundRequest, Route, build_support_agent
from rag_generator.agent.graph import _classify_with_rules
from rag_generator.agent.tools import ToolError
from rag_generator.generator import Generator
from rag_generator.knowledge_base import KnowledgeBase
from rag_generator.llm import LLMError


class FakeOrders:
    def __init__(self):
        self.refunds = []

    def get_order(self, order_id):
        if order_id == "ORD-1001":
            return OrderStatus(order_id="ORD-1001", status="SHIPPED", total=Decimal("1499.00"))
        raise ToolError("not found")

    def request_refund(self, req: RefundRequest) -> str:
        self.refunds.append(req)
        return "RF-9001"


class ScriptedLLM:
    name = "scripted"

    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, messages, **_):
        return self.reply


@pytest.fixture
def kb(samples):
    kb = KnowledgeBase("manual", dense=False, generator=Generator(use_llm=False))
    kb.add_documents(list((samples / "product_manual").iterdir()))
    return kb


def _run(agent, text, thread):
    return agent.invoke({"tenant": "acme", "question": text}, {"configurable": {"thread_id": thread}})


def test_knowledge_question_is_answered_from_kb(kb):
    agent = build_support_agent(kb, FakeOrders(), llm=None)
    out = _run(agent, "What does error E2 mean?", "t1")
    assert "fan motor" in out["answer"].lower()


def test_order_status_uses_the_order_client(kb):
    agent = build_support_agent(kb, FakeOrders(), llm=None)
    out = _run(agent, "Where is my order ORD-1001?", "t2")
    assert "SHIPPED" in out["answer"] and "1499.00" in out["answer"]


def test_refund_pauses_for_approval_and_only_moves_money_after_resume(kb):
    orders = FakeOrders()
    agent = build_support_agent(kb, orders, llm=None)
    paused = agent.invoke(
        {"tenant": "acme", "question": "I want a refund for ORD-1001, the item arrived broken"},
        {"configurable": {"thread_id": "refund-1"}},
    )
    assert "__interrupt__" in paused
    assert orders.refunds == []  # nothing submitted while waiting for a human

    done = agent.invoke(
        Command(resume={"approved": True, "lines": [{"item_id": "ITEM-42", "quantity": 1}]}),
        {"configurable": {"thread_id": "refund-1"}},
    )
    assert done["refund_reference"] == "RF-9001"
    assert len(orders.refunds) == 1
    assert orders.refunds[0].lines[0].item_id == "ITEM-42"


def test_rejected_refund_never_calls_the_backend(kb):
    orders = FakeOrders()
    agent = build_support_agent(kb, orders, llm=None)
    agent.invoke({"tenant": "acme", "question": "refund for ORD-1001 please"}, {"configurable": {"thread_id": "r2"}})
    done = agent.invoke(Command(resume={"approved": False}), {"configurable": {"thread_id": "r2"}})
    assert orders.refunds == []
    assert "not approved" in done["answer"]


def test_llm_classifier_output_is_validated_and_falls_back(kb):
    # The model returns an intent outside the allowed set. Validation rejects it, the repair also fails,
    # and the deterministic classifier takes over.
    bad = ScriptedLLM('{"intent": "transfer_funds"}')
    agent = build_support_agent(kb, FakeOrders(), llm=bad)
    out = _run(agent, "What does error E2 mean?", "t3")
    assert "fan motor" in out["answer"].lower()


def test_rule_classifier_requires_order_id_for_order_intents():
    assert _classify_with_rules("refund please").intent == "knowledge"
    assert _classify_with_rules("refund for ORD-1001").intent == "refund"
    assert Route(intent="knowledge").order_id is None
    with pytest.raises(ValueError):
        Route(intent="order_status")


def test_refund_request_validation_rejects_bad_input():
    with pytest.raises(ValueError):
        RefundRequest(order_id="ORD-1001", lines=[], reason="ok reason")
    with pytest.raises(ValueError):
        RefundRequest(order_id="ORD-1001", lines=[{"item_id": "I-1", "quantity": 0}], reason="ok reason")
    with pytest.raises(ValueError):
        RefundRequest(order_id="ORD-1001", lines=[{"item_id": "I-1", "quantity": 1}], reason="bad\x00reason")


def test_llm_error_in_classifier_does_not_crash(kb):
    class Down:
        name = "down"

        def complete(self, *a, **k):
            raise LLMError("unavailable")

    out = _run(build_support_agent(kb, FakeOrders(), llm=Down()), "What does error E2 mean?", "t4")
    assert out["answer"]
