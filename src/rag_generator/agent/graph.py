"""LangGraph support agent.

    classify ──┬── knowledge ──────────────────────────────┐
               ├── order_status ───────────────────────────┤
               └── refund_review ──(interrupt)── refund ───┤
                                                           ▼
                                                         finish

`refund_review` calls LangGraph's interrupt(). The run stops there and the state is checkpointed.
A human approves or rejects it through Command(resume=...). Money only moves on the `refund`
node, which runs only after an explicit approval. The checkpointer is injected, so production can
use Postgres and tests can use memory.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from ..knowledge_base import KnowledgeBase
from ..llm import ChatClient, LLMError, complete_structured
from .schemas import RefundLine, RefundRequest, Route
from .tools import OrderClient, ToolError

CLASSIFIER_PROMPT = (
    "Classify the customer's message. intent is one of: knowledge (policy, product or how-to questions), "
    "order_status (asks about an order's status), refund (asks for money back or a return). "
    "Set order_id when the message names an order."
)


class AgentState(TypedDict, total=False):
    tenant: str
    question: str
    intent: Literal["knowledge", "order_status", "refund"]
    order_id: str | None
    refund_lines: list[dict[str, Any]]
    answer: str
    approved: bool
    refund_reference: str


class _Deps:
    """Dependencies closed over by the nodes. Keeps the graph itself free of globals."""

    def __init__(self, kb: KnowledgeBase, orders: OrderClient, llm: ChatClient | None) -> None:
        self.kb = kb
        self.orders = orders
        self.llm = llm


def _classify_with_rules(question: str) -> Route:
    """Deterministic fallback used when no model is configured or the model's output won't validate."""
    import re

    q = question.lower()
    # Order ids contain at least one digit, which keeps plain words like "where" or "refund" from matching.
    order = re.search(r"\b(?=[A-Za-z0-9_-]*\d)([A-Za-z0-9_-]{4,64})\b", question)
    order_id = order.group(1) if order else None
    if "refund" in q or "money back" in q or "return" in q:
        return Route(intent="refund", order_id=order_id) if order_id else Route(intent="knowledge")
    if "order" in q and order_id:
        return Route(intent="order_status", order_id=order_id)
    return Route(intent="knowledge")


def _classify(deps: _Deps):
    def node(state: AgentState) -> AgentState:
        route: Route | None = None
        if deps.llm is not None:
            try:
                route = complete_structured(deps.llm, Route, CLASSIFIER_PROMPT, state["question"])
            except LLMError:
                route = None
        if route is None:
            route = _classify_with_rules(state["question"])
        return {"intent": route.intent, "order_id": route.order_id}

    return node


def _knowledge(deps: _Deps):
    def node(state: AgentState) -> AgentState:
        ans = deps.kb.ask(state["question"])
        return {"answer": ans.text}

    return node


def _order_status(deps: _Deps):
    def node(state: AgentState) -> AgentState:
        try:
            order = deps.orders.get_order(state["order_id"] or "")
            return {"answer": f"Order {order.order_id} is {order.status}. Total {order.total} {order.currency}."}
        except ToolError:
            return {"answer": "I couldn't load that order. Please check the order number and try again."}

    return node


def _refund_review(state: AgentState) -> AgentState:
    """Pause the graph. The resume payload comes from a human reviewer."""
    decision = interrupt({
        "action": "refund",
        "order_id": state.get("order_id"),
        "question": state["question"],
        "message": "Refund needs manager approval before it is submitted.",
    })
    if not isinstance(decision, dict):
        return {"approved": False, "refund_lines": []}
    return {
        "approved": bool(decision.get("approved")),
        "refund_lines": list(decision.get("lines", [])),
    }


def _refund(deps: _Deps):
    def node(state: AgentState) -> AgentState:
        if not state.get("approved"):
            return {"answer": "The refund was not approved. A team member will follow up."}
        if not state.get("refund_lines"):
            return {"answer": "No order lines were selected for the refund, so nothing was submitted."}
        try:
            req = RefundRequest(
                order_id=state["order_id"] or "",
                lines=[RefundLine(**ln) for ln in state.get("refund_lines", [])],
                reason=state["question"][:300],
            )
            ref = deps.orders.request_refund(req)
        except (ToolError, ValueError) as exc:
            return {"answer": f"The refund could not be submitted ({type(exc).__name__}). Please try again."}
        return {"refund_reference": ref, "answer": f"Refund submitted. Reference {ref}."}

    return node


def build_support_agent(kb: KnowledgeBase, orders: OrderClient, llm: ChatClient | None = None,
                        checkpointer: BaseCheckpointSaver | None = None):
    deps = _Deps(kb, orders, llm)
    g = StateGraph(AgentState)
    g.add_node("classify", _classify(deps))
    g.add_node("knowledge", _knowledge(deps))
    g.add_node("order_status", _order_status(deps))
    g.add_node("refund_review", _refund_review)
    g.add_node("refund", _refund(deps))

    g.add_edge(START, "classify")
    g.add_conditional_edges(
        "classify",
        lambda s: s["intent"],
        {"knowledge": "knowledge", "order_status": "order_status", "refund": "refund_review"},
    )
    g.add_edge("knowledge", END)
    g.add_edge("order_status", END)
    g.add_edge("refund_review", "refund")
    g.add_edge("refund", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())
