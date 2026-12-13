"""Tools the agent may call. The production client calls the pretail backend over HTTPS with the
customer's own session token, so the backend's authorisation rules still apply."""

from __future__ import annotations

from typing import Protocol

import httpx
from pydantic import ValidationError

from .schemas import OrderStatus, RefundRequest


class ToolError(RuntimeError):
    pass


class OrderClient(Protocol):
    def get_order(self, order_id: str) -> OrderStatus: ...

    def request_refund(self, req: RefundRequest) -> str: ...


class PretailOrderClient:
    """Calls GET /api/orders/:id and POST /api/orders/:id/refund on the pretail backend."""

    def __init__(self, base_url: str, session_token: str, *, timeout: float = 10.0, transport=None) -> None:
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(
            timeout=timeout,
            headers={"Authorization": f"Bearer {session_token}"},
            transport=transport,
        )

    def get_order(self, order_id: str) -> OrderStatus:
        try:
            r = self._client.get(f"{self._base}/api/orders/{order_id}")
            r.raise_for_status()
            data = r.json().get("data", r.json())
            return OrderStatus(order_id=order_id, status=str(data["status"]), total=data["total"],
                               currency=data.get("currency", "INR"))
        except (httpx.HTTPError, KeyError, ValidationError, ValueError) as exc:
            raise ToolError("Could not load the order") from exc

    def request_refund(self, req: RefundRequest) -> str:
        try:
            r = self._client.post(
                f"{self._base}/api/orders/{req.order_id}/refund",
                json={
                    "lines": [{"itemId": ln.item_id, "quantity": ln.quantity} for ln in req.lines],
                    "reason": req.reason,
                },
            )
            r.raise_for_status()
            body = r.json()
            data = body.get("data", body) if isinstance(body, dict) else {}
            return str(data.get("refundId") or data.get("id") or "submitted")
        except (httpx.HTTPError, ValueError) as exc:
            raise ToolError("Refund request failed") from exc
