from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from inneros_commerce.commerce_auth import (
    assert_public_tenant,
    buyer_may_access_order,
    is_admin_request,
    require_admin,
    require_ops,
)
from inneros_commerce.models import SellerEntity
from inneros_commerce.service import CommerceService

router = APIRouter(prefix="/api/commerce", tags=["commerce"])
_service: CommerceService | None = None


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
    order_intent: str = Field(default="checkout", pattern="^(checkout|order)$")


class MixedCartBody(BaseModel):
    tenant_id: str = Field(min_length=2, max_length=80)
    lines: list[LineIn]
    buyer_email: str
    terms_version: str
    order_intent: str = Field(default="checkout", pattern="^(checkout|order)$")


class QuoteBody(BaseModel):
    seller_entity: SellerEntity
    tenant_id: str = Field(min_length=2, max_length=80)
    lines: list[LineIn]
    buyer_email: str
    notes: str = ""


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


def _require_order_access(request: Request, order_id: str, tenant_id: str) -> dict[str, Any]:
    order = get_service().store.get_order(order_id)
    if not order or not buyer_may_access_order(request, order, tenant_id):
        raise HTTPException(status_code=403, detail="order_auth_required")
    return order


def _stripe_error_status(result: dict[str, Any]) -> int:
    if result.get("retryable"):
        return 503
    if result.get("error") == "idempotency_key_conflict":
        return 409
    return 400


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


@router.get("/payment-methods")
def payment_methods() -> dict[str, Any]:
    return get_service().payment_methods()


@router.get("/catalog/families/{seller_entity}")
def catalog_families(seller_entity: SellerEntity, storefront: bool = True) -> dict[str, Any]:
    return {"families": get_service().list_catalog_families(seller_entity, storefront=storefront)}


@router.get("/catalog/{seller_entity}")
def catalog(
    request: Request,
    seller_entity: SellerEntity,
    public_only: bool = True,
    storefront: bool = False,
    channel: str = "innerchispa",
) -> dict[str, Any]:
    admin = is_admin_request(request)
    if not public_only and not admin:
        raise HTTPException(status_code=403, detail="catalog_full_requires_admin")
    effective_public = True if storefront else public_only
    svc = get_service()
    if storefront:
        items = svc.list_catalog(seller_entity, storefront_browse=True)
    else:
        items = svc.list_catalog(seller_entity, public_offer=effective_public and not admin)
    if storefront:
        if channel not in ("innerchispa", "pcdoctor", "creatorcore"):
            raise HTTPException(422, "invalid_channel")
        items = [i for i in items if channel in i.get("storefront_channels", ["innerchispa", "pcdoctor", "creatorcore"])]
    return {
        "catalog_version": svc.catalog.meta.get("catalog_version"),
        "mode": "storefront" if storefront else ("public" if effective_public else "full"),
        "items": items,
    }


@router.post("/quotes")
def create_quote(request: Request, body: QuoteBody) -> dict[str, Any]:
    admin = is_admin_request(request)
    assert_public_tenant(body.tenant_id, admin=admin)
    result = get_service().create_commercial_quote(
        seller_entity=body.seller_entity,
        tenant_id=body.tenant_id,
        lines=[line.model_dump() for line in body.lines],
        buyer_email=body.buyer_email,
        notes=body.notes,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result)
    return result


@router.post("/carts/checkout")
def mixed_cart_checkout(request: Request, body: MixedCartBody) -> dict[str, Any]:
    admin = is_admin_request(request)
    assert_public_tenant(body.tenant_id, admin=admin)
    result = get_service().create_orders_from_mixed_cart(
        tenant_id=body.tenant_id,
        lines=[line.model_dump() for line in body.lines],
        buyer_email=body.buyer_email,
        terms_version=body.terms_version,
        client_ip=request.client.host if request.client else "unknown",
        user_agent=request.headers.get("user-agent", ""),
        order_intent=body.order_intent,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result)
    return result


@router.post("/orders")
def create_order(request: Request, body: CreateOrderBody) -> dict[str, Any]:
    admin = is_admin_request(request)
    assert_public_tenant(body.tenant_id, admin=admin)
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
        order_intent=body.order_intent,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result)
    return result


@router.post("/stripe/checkout")
def stripe_checkout(body: StripeCheckoutBody, request: Request) -> dict[str, Any]:
    import os
    from urllib.parse import urlsplit
    if os.environ.get("INNEROS_COMMERCE_MANAGED_STOREFRONT") == "true":
        for url in (body.success_url, body.cancel_url):
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.hostname not in (
                "innerchispa.us", "www.innerchispa.us", "pcdoctor.ai", "www.pcdoctor.ai",
                "creatorcore.ai", "www.creatorcore.ai") or parsed.username or parsed.password
                or parsed.port not in (None,443) or not parsed.path.startswith("/commerce/")):
                raise HTTPException(422, "invalid_checkout_return_url")
    if body.environment not in ("test", "live"):
        raise HTTPException(status_code=400, detail="invalid_environment")
    _require_order_access(request, body.order_id, body.tenant_id)
    result = get_service().start_stripe_checkout(
        order_id=body.order_id,
        tenant_id=body.tenant_id,
        environment=body.environment,
        idempotency_key=body.idempotency_key,
        success_url=checkout_return_url(body.success_url),
        cancel_url=body.cancel_url,
        client_ip=request.client.host if request.client else "unknown",
    )
    if not result.get("ok"):
        raise HTTPException(status_code=_stripe_error_status(result), detail=result)
    return result


@router.post("/stripe/payment-link")
def stripe_payment_link(body: StripePaymentLinkBody, request: Request) -> dict[str, Any]:
    if body.environment not in ("test", "live"):
        raise HTTPException(status_code=400, detail="invalid_environment")
    _require_order_access(request, body.order_id, body.tenant_id)
    result = get_service().start_stripe_payment_link(
        order_id=body.order_id,
        tenant_id=body.tenant_id,
        environment=body.environment,
        idempotency_key=body.idempotency_key,
        client_ip=request.client.host if request.client else "unknown",
        queue_notification=body.queue_notification,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=_stripe_error_status(result), detail=result)
    return result


@router.get("/admin/payment-deliveries/pending")
def pending_payment_deliveries(request: Request, limit: int = 50) -> dict[str, Any]:
    require_ops(request)
    return {"items": get_service().list_pending_payment_deliveries(limit=limit)}


@router.get("/admin/transactions")
def admin_transactions(
    request: Request, limit: int = 200, order_id: str | None = None
) -> dict[str, Any]:
    require_admin(request)
    svc = get_service()
    return {
        "items": svc.list_transactions(limit=limit, order_id=order_id),
        "summary": svc.transaction_summary(),
    }


@router.get("/admin/subscriptions")
def admin_subscriptions(request: Request, limit: int = 100) -> dict[str, Any]:
    require_admin(request)
    return {"items": get_service().list_subscriptions(limit=limit)}


@router.post("/admin/email-outbox/process")
def process_email_outbox(request: Request, limit: int = 25) -> dict[str, Any]:
    require_ops(request)
    return get_service().process_email_outbox(limit=limit)


@router.post("/admin/orders/{order_id}/confirm-payment")
def admin_confirm_payment(request: Request, order_id: str) -> dict[str, Any]:
    require_admin(request)
    result = get_service().operator_confirm_payment(order_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@router.post("/admin/orders/{order_id}/activate")
def admin_activate_order(request: Request, order_id: str) -> dict[str, Any]:
    require_admin(request)
    result = get_service().operator_activate_order(order_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@router.post("/stripe/webhook/{environment}")
async def stripe_webhook(
    environment: str,
    request: Request,
) -> dict[str, Any]:
    stripe_signature = request.headers.get("Stripe-Signature")
    if environment not in ("test", "live"):
        raise HTTPException(status_code=400, detail="invalid_environment")
    payload = await request.body()
    if not stripe_signature:
        raise HTTPException(status_code=400, detail="missing_signature")
    result = get_service().handle_stripe_webhook(
        environment=environment,
        payload=payload,
        signature_header=stripe_signature,
    )
    if result.get("pending"):
        return result
    if not result.get("ok"):
        status_code = 503 if result.get("retryable") else 400
        raise HTTPException(status_code=status_code, detail=result)
    return result


class FinanceQuoteBody(BaseModel):
    amount: str
    currency: str = "USD"
    direct_cost: str | None = None


@router.post("/finance/quote")
def finance_quote(request: Request, body: FinanceQuoteBody) -> dict[str, Any]:
    require_admin(request)
    direct = Decimal(body.direct_cost) if body.direct_cost else None
    return get_service().finance_quote(
        amount=Decimal(body.amount),
        currency=body.currency,
        direct_cost=direct,
    )


@router.get("/entitlements")
def entitlements(request: Request, tenant_id: str) -> dict[str, Any]:
    require_admin(request)
    return {"items": get_service().list_tenant_entitlements(tenant_id)}


@router.get("/orders/{order_id}")
def get_order(request: Request, order_id: str, tenant_id: str) -> dict[str, Any]:
    order = get_service().store.get_order(order_id)
    if not order or not buyer_may_access_order(request, order, tenant_id):
        raise HTTPException(status_code=404, detail="not_found")
    return get_service().reconcile_order(order_id, tenant_id) or {}


@router.get("/quotes/{quote_id}")
def get_quote(request: Request, quote_id: str, tenant_id: str) -> dict[str, Any]:
    quote = get_service().store.get_quote(quote_id)
    if not quote:
        raise HTTPException(status_code=404, detail="not_found")
    if quote["tenant_id"] != tenant_id and not is_admin_request(request):
        raise HTTPException(status_code=404, detail="not_found")
    return quote


@router.get("/inventory-hint/{sku}")
def inventory_hint(request: Request, sku: str) -> dict[str, Any]:
    require_admin(request)
    from inneros_commerce.contifico_bridge import inventory_hint_for_sku

    return inventory_hint_for_sku(sku)


@router.post("/admin/emergency-stop")
def emergency_stop(request: Request, enabled: bool) -> dict[str, Any]:
    require_admin(request)
    return get_service().emergency_stop(enabled)

from inneros_commerce.catalog_admin import router as catalog_admin_router
router.include_router(catalog_admin_router)
from inneros_commerce.inquiries import router as inquiries_router
router.include_router(inquiries_router)
from inneros_commerce.second_brain import public_router as second_brain_public_router
router.include_router(second_brain_public_router)
from inneros_commerce.second_brain import admin_router as second_brain_admin_router
router.include_router(second_brain_admin_router)
from inneros_commerce.stripe_receipts import router as stripe_receipts_router, checkout_return_url
router.include_router(stripe_receipts_router)
