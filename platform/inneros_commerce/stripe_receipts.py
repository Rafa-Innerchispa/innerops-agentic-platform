"""Minimal buyer receipt, recovered by the unguessable Stripe Checkout Session ID.

No emails, tenant identifiers, access tokens or internal catalog/cost metadata are
returned. This read-only endpoint never marks an order paid or fulfills it.
"""
from __future__ import annotations

from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from inneros_commerce.money import quantize_money

router = APIRouter(prefix="/stripe", tags=["stripe-receipts"])


class ReceiptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(
        pattern=r"^cs_(?:test_|live_)?[A-Za-z0-9]{12,240}$", max_length=250
    )


def checkout_return_url(url: str) -> str:
    """Let Stripe insert its actual session ID; never infer payment from return."""
    parsed = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parsed.query) if k != "session_id"]
    query.append(("session_id", "{CHECKOUT_SESSION_ID}"))
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query, safe="{}"), "")
    )


def receipt_for_session(store, session_id: str) -> dict:
    with store._lock:
        matches = store._conn.execute(
            """SELECT payment_id,order_id,environment,status
               FROM commercial_payments
               WHERE provider='stripe' AND provider_ref=? LIMIT 2""",
            (session_id,),
        ).fetchall()
        if len(matches) != 1:
            raise HTTPException(404, "receipt_not_found")
        payment = dict(matches[0])
        order = store.get_order(payment["order_id"])
    if not order:
        raise HTTPException(404, "receipt_not_found")
    if (
        payment["environment"] not in ("test", "live")
        or (session_id.startswith("cs_test_") and payment["environment"] != "test")
        or (session_id.startswith("cs_live_") and payment["environment"] != "live")
    ):
        raise HTTPException(404, "receipt_not_found")
    currency = order["currency"]
    lines = [
        {
            "title": line["title"],
            "sku": line["sku"],
            "quantity": line["quantity"],
            "unit_price": str(quantize_money(Decimal(str(line["unit_price"])), currency)),
            "line_total": str(quantize_money(Decimal(str(line["line_total"])), currency)),
        }
        for line in order.get("lines", [])
    ]
    paid = payment["status"] == "succeeded" and order["status"] in ("paid", "fulfilled")
    return {
        "ok": True,
        "order_id": order["order_id"],
        "seller": {
            "ent_innerchispa": "InnerChispa LLC",
            "ent_pcdoctor": "PC Doctor S.A.",
        }.get(order["seller_entity"], "Vendedor por confirmar"),
        "currency": currency,
        "subtotal": str(quantize_money(Decimal(str(order["subtotal"])), currency)),
        "tax": str(quantize_money(Decimal(str(order["tax"])), currency)),
        "total": str(quantize_money(Decimal(str(order["total"])), currency)),
        "lines": lines,
        "payment_status": "paid" if paid else payment["status"],
        "order_status": order["status"],
        # Commerce's technical fulfillment does not prove implementation delivery.
        "implementation_status": "to_coordinate" if paid else "awaiting_payment",
        "environment": payment["environment"],
        "sandbox": payment["environment"] == "test",
        "notification_status": "not_verified",
        "receipt_kind": "payment_summary_not_tax_invoice",
    }


@router.post("/receipt")
def stripe_receipt(body: ReceiptRequest, response: Response) -> dict:
    from inneros_commerce.api import get_service

    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return receipt_for_session(get_service().store, body.session_id)
