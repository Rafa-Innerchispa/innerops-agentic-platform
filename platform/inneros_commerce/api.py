from __future__ import annotations

import hmac
import os
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from inneros_commerce.models import SellerEntity
from inneros_commerce.service import CommerceService

router = APIRouter(prefix="/api/commerce", tags=["commerce"])
_service: CommerceService | None = None


def require_admin_token(
    x_commerce_admin_token: str | None = Header(None, alias="X-Commerce-Admin-Token"),
    authorization: str | None = Header(None),
) -> None:
    """Protect admin endpoints in production/cloud/staging or whenever token is configured."""
    expected = os.environ.get("INNEROS_COMMERCE_ADMIN_TOKEN", "").strip()
    plane = os.environ.get("INNEROS_COMMERCE_PLANE", "unknown").strip().lower()
    if not expected:
        if plane in ("cloud", "prod", "production", "staging"):
            raise HTTPException(503, "admin_token_not_configured")
        return
    provided = (x_commerce_admin_token or "").strip()
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(401, "invalid_admin_token")


def get_service() -> CommerceService:
    global _service
    if _service is None:
        _service = CommerceService()
    return _service


def set_service(service: CommerceService) -> None:
    global _service
    _service = service


class LineIn(BaseModel):
    sku: str
    quantity: int = Field(ge=1, le=99)


class CreateOrderBody(BaseModel):
    seller_entity: SellerEntity
    tenant_id: str = Field(min_length=2, max_length=80)
    lines: list[LineIn]
    buyer_email: str
    terms_version: str
    client_total: str | None = None


class StripeCheckoutBody(BaseModel):
    order_id: str
    tenant_id: str
    environment: str = "test"
    idempotency_key: str
    success_url: str
    cancel_url: str


class StripePaymentLinkBody(BaseModel):
    order_id: str
    tenant_id: str
    environment: str = "test"
    idempotency_key: str
    queue_notification: bool = True


@router.get("/health")
def commerce_health() -> dict[str, Any]:
    import os

    svc = get_service()
    return {
        "ok": True,
        "module": "inneros_commerce",
        "plane": os.environ.get("INNEROS_COMMERCE_PLANE", "unknown"),
        "catalog_skus": len(svc.catalog._items),
        "payments_enabled": svc.store.payments_enabled(),
        "local_providers": svc.local_provider_status(),
    }


@router.get("/catalog/{seller_entity}")
def catalog(
    seller_entity: SellerEntity,
    public_only: bool = True,
    storefront: bool = False,
) -> dict[str, Any]:
    svc = get_service()
    if storefront:
        items = svc.list_catalog(seller_entity, storefront_browse=True)
    else:
        items = svc.list_catalog(seller_entity, public_offer=public_only)
    return {
        "catalog_version": svc.catalog.meta.get("catalog_version"),
        "mode": "storefront" if storefront else ("public" if public_only else "full"),
        "items": items,
    }


@router.post("/orders")
def create_order(body: CreateOrderBody, request: Request) -> dict[str, Any]:
    client_total = Decimal(body.client_total) if body.client_total else None
    result = get_service().create_order(
        seller_entity=body.seller_entity,
        tenant_id=body.tenant_id,
        lines=[line.model_dump() for line in body.lines],
        buyer_email=body.buyer_email,
        terms_version=body.terms_version,
        client_ip=request.client.host if request.client else "unknown",
        user_agent=request.headers.get("user-agent", ""),
        client_total=client_total,
    )
    if not result.get("ok"):
        raise HTTPException(403, result)
    return result


@router.post("/stripe/checkout")
def stripe_checkout(body: StripeCheckoutBody, request: Request) -> dict[str, Any]:
    if body.environment not in ("test", "live"):
        raise HTTPException(400, "invalid_environment")
    result = get_service().start_stripe_checkout(
        order_id=body.order_id,
        tenant_id=body.tenant_id,
        environment=body.environment,
        idempotency_key=body.idempotency_key,
        success_url=body.success_url,
        cancel_url=body.cancel_url,
        client_ip=request.client.host if request.client else "unknown",
    )
    if not result.get("ok"):
        raise HTTPException(400, result)
    return result


@router.post("/stripe/payment-link")
def stripe_payment_link(body: StripePaymentLinkBody, request: Request) -> dict[str, Any]:
    if body.environment not in ("test", "live"):
        raise HTTPException(400, "invalid_environment")
    result = get_service().start_stripe_payment_link(
        order_id=body.order_id,
        tenant_id=body.tenant_id,
        environment=body.environment,
        idempotency_key=body.idempotency_key,
        client_ip=request.client.host if request.client else "unknown",
        queue_notification=body.queue_notification,
    )
    if not result.get("ok"):
        raise HTTPException(400, result)
    return result


@router.get("/admin/payment-deliveries/pending", dependencies=[Depends(require_admin_token)])
def pending_payment_deliveries(limit: int = 50) -> dict[str, Any]:
    """Outbox for SMTP/WhatsApp workers — pending payment URLs (lab/staging)."""
    return {"items": get_service().list_pending_payment_deliveries(limit=limit)}


@router.post("/stripe/webhook/{environment}")
async def stripe_webhook(
    environment: str,
    request: Request,
    stripe_signature: str | None = Header(None, alias="Stripe-Signature"),
) -> dict[str, Any]:
    if environment not in ("test", "live"):
        raise HTTPException(400, "invalid_environment")
    payload = await request.body()
    if not stripe_signature:
        raise HTTPException(400, "missing_signature")
    result = get_service().handle_stripe_webhook(
        environment=environment,
        payload=payload,
        signature_header=stripe_signature,
    )
    if not result.get("ok"):
        raise HTTPException(400, result)
    return result


class FinanceQuoteBody(BaseModel):
    amount: str
    currency: str = "USD"
    direct_cost: str | None = None


@router.post("/finance/quote")
def finance_quote(body: FinanceQuoteBody) -> dict[str, Any]:
    from decimal import Decimal

    direct = Decimal(body.direct_cost) if body.direct_cost else None
    return get_service().finance_quote(
        amount=Decimal(body.amount),
        currency=body.currency,
        direct_cost=direct,
    )


@router.get("/entitlements")
def entitlements(tenant_id: str) -> dict[str, Any]:
    return {"items": get_service().list_tenant_entitlements(tenant_id)}


@router.get("/orders/{order_id}")
def get_order(order_id: str, tenant_id: str) -> dict[str, Any]:
    rec = get_service().reconcile_order(order_id, tenant_id)
    if not rec:
        raise HTTPException(404, "not_found")
    return rec


@router.post("/admin/emergency-stop", dependencies=[Depends(require_admin_token)])
def emergency_stop(enabled: bool) -> dict[str, Any]:
    return get_service().emergency_stop(enabled)