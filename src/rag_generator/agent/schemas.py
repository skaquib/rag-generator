"""Pydantic models for everything the agent accepts from the model or from the commerce API.
Nothing reaches a tool call until it validates against one of these."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

ORDER_ID_PATTERN = r"^[A-Za-z0-9_-]{4,64}$"


class Route(BaseModel):
    intent: Literal["knowledge", "order_status", "refund"]
    order_id: str | None = Field(default=None, pattern=ORDER_ID_PATTERN, validate_default=True)

    @field_validator("order_id")
    @classmethod
    def _order_required_for_order_intents(cls, v, info):  # noqa: ANN001
        if info.data.get("intent") in {"order_status", "refund"} and not v:
            raise ValueError("order_id is required for order_status and refund")
        return v


class OrderStatus(BaseModel):
    order_id: str
    status: str
    total: Decimal = Field(ge=0)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")


class RefundLine(BaseModel):
    """One order line to refund. Matches the `lines` shape the pretail refund endpoint expects."""

    item_id: str = Field(pattern=ORDER_ID_PATTERN)
    quantity: int = Field(ge=1, le=1000)


class RefundRequest(BaseModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    lines: list[RefundLine] = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=3, max_length=300)

    @field_validator("reason")
    @classmethod
    def _no_control_characters(cls, v: str) -> str:
        if any(ord(c) < 32 for c in v):
            raise ValueError("reason contains control characters")
        return v.strip()
