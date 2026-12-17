"""Process Commerce email outbox + payment delivery queue via SMTP2GO."""

from __future__ import annotations

from typing import Any

from inneros_commerce.smtp2go_client import send_transactional_email, smtp2go_configured
from inneros_commerce.store import CommerceStore


def _render(template: str, payload: dict[str, Any]) -> tuple[str, str]:
    if template == "owner_quote_received":
        return (f"Commerce — nueva solicitud {payload.get('reference_code', '')}",
                f"Contacto: {payload.get('buyer_email', '')}\nReferencia: {payload.get('reference_code', '')}\n"
                f"Necesidad: {payload.get('notes', '')}\nProductos: {payload.get('lines', [])}\n")
    if template == "quote_submitted":
        ref = payload.get("reference_code", "")
        subject = f"InnerChispa — cotización recibida ({ref})"
        text = (
            f"Recibimos tu solicitud de cotización {ref}.\n"
            f"Un asesor revisará los productos solicitados y responderá a {payload.get('buyer_email', '')}.\n"
        )
        return subject, text
    if template == "order_pending_payment":
        subject = f"InnerChispa — pedido {payload.get('order_id')} pendiente de pago"
        text = (
            f"Pedido: {payload.get('order_id')}\n"
            f"Total: {payload.get('total')} {payload.get('currency')}\n"
            f"Estado: pendiente de pago coordinado.\n"
        )
        return subject, text
    if template == "order_paid":
        subject = f"InnerChispa — pago confirmado ({payload.get('order_id', '')})"
        text = (
            f"Recibimos tu pago del pedido {payload.get('order_id', '')}.\n"
            f"Total: {payload.get('total', '')} {payload.get('currency', '')}\n"
            f"Contacto: {payload.get('buyer_email', '')}\n"
            "Nuestro equipo coordinará contigo los siguientes pasos.\n"
        )
        return subject, text
    if template == "owner_order_paid":
        subject = f"Commerce — pago confirmado ({payload.get('order_id', '')})"
        text = (
            f"Pedido pagado: {payload.get('order_id', '')}\n"
            f"Cliente: {payload.get('buyer_email', '')}\n"
            f"Total: {payload.get('total', '')} {payload.get('currency', '')}\n"
            f"Entidad: {payload.get('seller_entity', '')}\n"
        )
        return subject, text
    if template == "payment_link":
        subject = "InnerChispa — enlace de pago seguro"
        text = f"Completa tu pago en: {payload.get('payment_url')}\n"
        return subject, text
    subject = f"InnerChispa — {template}"
    return subject, str(payload)


def process_commerce_email_batch(store: CommerceStore, *, limit: int = 25) -> dict[str, Any]:
    if not smtp2go_configured():
        return {"ok": False, "error": "smtp2go_not_configured", "processed": 0}
    sent = failed = 0
    for row in store.list_pending_emails(limit=limit):
        payload = row["payload"] or {}
        subject, text = _render(row["template"], payload)
        result = send_transactional_email(
            to_email=row["recipient"],
            subject=subject,
            text_body=text,
            seller_entity=payload.get("seller_entity"),
        )
        if result.get("ok"):
            store.mark_email_delivery(
                row["message_id"], status="sent", provider_message_id=str(result.get("provider_message_id") or "")
            )
            sent += 1
        else:
            store.mark_email_delivery(row["message_id"], status="pending", error=str(result.get("error")))
            failed += 1
    for delivery in store.list_pending_payment_deliveries(limit=limit):
        subject, text = _render(
            "payment_link",
            {"payment_url": delivery["payment_url"], "order_id": delivery["order_id"]},
        )
        result = send_transactional_email(
            to_email=delivery["recipient"],
            subject=subject,
            text_body=text,
            seller_entity=delivery.get("seller_entity"),
        )
        if result.get("ok"):
            store.mark_payment_delivery(delivery["delivery_id"], status="sent")
            sent += 1
        else:
            store.mark_payment_delivery(
                delivery["delivery_id"], status="pending", error=str(result.get("error"))
            )
            failed += 1
    return {"ok": True, "sent": sent, "failed": failed}


if __name__ == "__main__":
    import json
    import os

    db_path = os.environ.get("INNEROS_COMMERCE_DB_PATH")
    role = os.environ.get("INNEROS_COMMERCE_ROLE", "primary").strip().lower()
    if role == "backup_readonly":
        print(json.dumps({"ok": False, "skipped": "backup_readonly"}))
    else:
        _store = CommerceStore(db_path) if db_path else CommerceStore()
        print(json.dumps(process_commerce_email_batch(_store)))
