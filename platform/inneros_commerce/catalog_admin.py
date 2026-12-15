"""Versioned public-store offers. Never edits source catalog or customer contracts."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import replace
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from inneros_commerce.commerce_auth import is_admin_request, _admin_token
from inneros_commerce.commercial_permissions import buyer_catalog_payload, permissions_for_item
from inneros_commerce.models import CommercialStatus, SellerEntity

router = APIRouter(prefix="/admin", tags=["catalog administration"])
COOKIE = "__Secure-commerce-catalog"
CHANNELS = ("innerchispa", "pcdoctor", "creatorcore")


class OfferEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    title: str = Field(min_length=3, max_length=180)
    unit_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    billing_kind: Literal["one_time", "monthly", "annual"] = "one_time"
    publish: bool = False
    quote: bool = False
    order: bool = False
    stripe_test: bool = False
    stripe_live: bool = False
    channels: list[Literal["innerchispa", "pcdoctor", "creatorcore"]] = Field(default_factory=list, max_length=3)
    includes: list[str] = Field(default_factory=list, max_length=20)
    reason: str = Field(min_length=5, max_length=500)


def initialize(store):
    with store.transaction() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS storefront_offers (
          sku TEXT PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS storefront_offer_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT NOT NULL,
          revision INTEGER NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
          reason TEXT NOT NULL, actor TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        """)


def saved_offer(store, sku):
    with store._lock:
        row = store._conn.execute("SELECT revision,payload FROM storefront_offers WHERE sku=?", (sku,)).fetchone()
    return (row["revision"], json.loads(row["payload"])) if row else (0, None)


def apply_offer(store, item):
    if item is None:
        return None
    revision, data = saved_offer(store, item.sku)
    if data is None:
        return item
    flags = {"can_publish": data["publish"], "can_request_quote": data["quote"],
             "can_place_order": data["order"], "can_checkout_test": data["stripe_test"],
             "can_checkout_live": data["stripe_live"]}
    metadata = dict(item.metadata, publicar_web=data["publish"], no_publicar=False,
                    requiere_aprobacion_owner=False, solo_cotizacion=not data["order"],
                    pedido_autorizado=data["order"], checkout_test_enabled=data["stripe_test"],
                    checkout_live_enabled=data["stripe_live"], stripe_ok=True,
                    storefront_permissions=flags, storefront_channels=data["channels"],
                    storefront_revision=revision)
    metadata["qué_incluye"] = data["includes"]
    return replace(item, title=data["title"], unit_price=Decimal(data["unit_price"] or "0"),
                   price_tbd=data["unit_price"] is None, billing_kind=data["billing_kind"],
                   subscription_interval={"monthly":"month", "annual":"year"}.get(data["billing_kind"]),
                   commercial_status=CommercialStatus.APPROVED if data["order"] else CommercialStatus.QUOTE_ONLY,
                   checkout_enabled=data["stripe_test"] or data["stripe_live"], metadata=metadata)


def validate_offer(item, data):
    if any(len(s) > 500 or not s.strip() for s in data.includes):
        raise HTTPException(422, "invalid_scope")
    if len(set(data.channels)) != len(data.channels):
        raise HTTPException(422, "duplicate_channels")
    if (data.quote or data.order) and not data.publish:
        raise HTTPException(422, "publish_required")
    if data.publish and (not data.channels or not (data.quote or data.order)):
        raise HTTPException(422, "choose_channel_and_quote_or_order")
    if data.order and (data.unit_price is None or not data.includes):
        raise HTTPException(422, "order_requires_price_and_scope")
    if (data.stripe_test or data.stripe_live) and (not data.order or item.seller_entity != SellerEntity.INNERCHISPA_LLC):
        raise HTTPException(422, "stripe_requires_llc_order")
    # The current payment engine charges an order once. Never label that a subscription.
    if (data.stripe_test or data.stripe_live) and data.billing_kind != "one_time":
        raise HTTPException(422, "recurring_billing_not_yet_supported_use_quote")
    if data.stripe_live and not data.stripe_test:
        raise HTTPException(422, "validate_stripe_test_first")


def save_offer(store, item, data, actor="catalog-owner"):
    validate_offer(item, data)
    payload = data.model_dump(mode="json", exclude={"revision", "reason"})
    with store.transaction() as conn:
        row = conn.execute("SELECT revision,payload FROM storefront_offers WHERE sku=?", (item.sku,)).fetchone()
        revision = row["revision"] if row else 0
        if revision != data.revision:
            raise HTTPException(409, "offer_changed_reload_before_saving")
        after = json.dumps(payload, ensure_ascii=False)
        conn.execute("INSERT INTO storefront_offers(sku,revision,payload) VALUES(?,?,?) ON CONFLICT(sku) DO UPDATE SET revision=excluded.revision,payload=excluded.payload,updated_at=CURRENT_TIMESTAMP", (item.sku,revision+1,after))
        conn.execute("INSERT INTO storefront_offer_audit(sku,revision,before_json,after_json,reason,actor) VALUES(?,?,?,?,?,?)", (item.sku,revision+1,row["payload"] if row else "null",after,data.reason,actor))
    return revision + 1


def _service():
    from inneros_commerce.api import get_service
    return get_service()


def _write_guard():
    if os.environ.get("INNEROS_COMMERCE_ROLE", "").lower() == "backup_readonly" or os.environ.get("INNEROS_COMMERCE_WRITE_ENABLED", "true").lower() not in ("true","1","yes","on"):
        raise HTTPException(503, "read_only_backup_node")


def _same_origin(request):
    origin = request.headers.get("origin", "")
    allowed = os.environ.get("INNEROS_COMMERCE_ADMIN_ORIGIN", "").strip() or str(request.base_url).rstrip("/")
    if origin != allowed:
        raise HTTPException(403, "same_origin_required")


def _sign(value):
    secret = _admin_token()
    if len(secret) < 32:
        raise HTTPException(503, "configure_strong_catalog_admin_credential")
    return hmac.new(secret.encode(), ("catalog-session:"+value).encode(), hashlib.sha256).hexdigest()


def _session(request, *, mutation=False):
    try:
        value, signature = request.cookies.get(COOKIE, "").rsplit(".", 1)
        exp, nonce = value.split(":",1)
        if not secrets.compare_digest(signature, _sign(value)) or not int(exp) > time.time():
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(401, "catalog_login_required") from None
    if mutation:
        _same_origin(request)
        _write_guard()
        if not secrets.compare_digest(request.headers.get("X-Commerce-CSRF", ""), nonce):
            raise HTTPException(403, "csrf_required")
    return nonce


@router.post("/session")
def login(request: Request, response: Response):
    _same_origin(request)
    _write_guard()
    if not is_admin_request(request):
        raise HTTPException(401, "invalid_admin_credential")
    nonce = secrets.token_hex(24)
    value = f"{int(time.time())+1800}:{nonce}"
    response.set_cookie(COOKIE, value+"."+_sign(value), max_age=1800, secure=True, httponly=True, samesite="strict", path="/api/commerce/admin")
    response.headers["Cache-Control"] = "no-store"
    return {"ok":True, "csrf":nonce, "expires_in":1800}


@router.get("/session")
def session(request: Request):
    return {"ok":True, "csrf":_session(request)}


@router.post("/session/logout")
def logout(request: Request, response: Response):
    _session(request, mutation=True)
    response.delete_cookie(COOKIE, path="/api/commerce/admin", secure=True, httponly=True, samesite="strict")
    return {"ok":True}


def admin_item(svc, item):
    revision, saved = saved_offer(svc.store, item.sku)
    # Start unconfigured products as drafts, regardless of historical source flags/prices.
    draft = {"title":item.title, "unit_price":None, "billing_kind":item.billing_kind if item.billing_kind in ("monthly","annual") else "one_time", "publish":False,"quote":False,"order":False,"stripe_test":False,"stripe_live":False,"channels":[],"includes":item.metadata.get("qué_incluye",[])}
    effective = apply_offer(svc.store, item)
    return {"sku":item.sku,"seller":item.seller_entity.value,"family":item.family,
            "currency":item.currency,"revision":revision,"offer":saved or draft,"effective_permissions":permissions_for_item(effective)}


@router.get("/catalog")
def catalog(request: Request):
    _session(request)
    svc = _service()
    return {"items":[admin_item(svc,item) for item in svc.catalog._items.values()],
            "scope":"storefront_only", "channels":CHANNELS,"existing_contracts_unchanged":True,
            "payments_enabled":svc.store.payments_enabled(),
            "stripe_test_ready":bool(svc.broker.stripe_credentials("test")),
            "stripe_live_ready":bool(svc.broker.stripe_credentials("live")),
            "recurring_checkout_supported":False}


@router.post("/catalog/{sku}")
def edit(request: Request, sku: str, body: OfferEdit):
    _session(request, mutation=True)
    svc = _service()
    item = svc.catalog.get(sku)
    if item is None:
        raise HTTPException(404, "unknown_sku")
    for enabled, env in ((body.stripe_test,"test"),(body.stripe_live,"live")):
        if enabled and not svc.broker.stripe_credentials(env):
            raise HTTPException(422, f"stripe_{env}_credentials_missing")
    save_offer(svc.store,item,body)
    return {"ok":True,"item":admin_item(svc,item),"existing_contracts_unchanged":True}


@router.get("/catalog/{sku}/history")
def history(request: Request, sku: str):
    _session(request)
    with _service().store._lock:
        rows = _service().store._conn.execute("SELECT revision,reason,actor,created_at,before_json,after_json FROM storefront_offer_audit WHERE sku=? ORDER BY revision DESC LIMIT 50", (sku,)).fetchall()
    return {"items":[dict(r) for r in rows]}


class PaymentSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    reason: str = Field(min_length=5, max_length=500)


@router.post("/catalog-payments")
def payment_switch(request: Request, body: PaymentSwitch):
    _session(request, mutation=True)
    svc = _service()
    if body.enabled and not (svc.broker.stripe_credentials("test") or svc.broker.stripe_credentials("live")):
        raise HTTPException(422, "stripe_credentials_missing")
    if os.environ.get("INNEROS_COMMERCE_MANAGED_STOREFRONT") != "true":
        raise HTTPException(403, "dedicated_storefront_required")
    with svc.store.transaction() as conn:
        before = svc.store.payments_enabled()
        conn.execute("INSERT OR REPLACE INTO commerce_settings(key,value) VALUES('payments_enabled',?)", ("true" if body.enabled else "false",))
        conn.execute("INSERT INTO storefront_offer_audit(sku,revision,before_json,after_json,reason,actor) VALUES(?,?,?,?,?,?)", ("@payments",0,json.dumps(before),json.dumps(body.enabled),body.reason,"catalog-owner"))
    return {"ok":True,"payments_enabled":body.enabled}


@router.get("/requests")
def requests_inbox(request: Request):
    _session(request)
    store = _service().store
    with store._lock:
        quotes = store._conn.execute("SELECT quote_id,reference_code,buyer_email,notes,status,created_at FROM commercial_quotes WHERE tenant_id='storefront' ORDER BY created_at DESC LIMIT 100").fetchall()
        orders = store._conn.execute("SELECT order_id,buyer_email,seller_entity,total,currency,status,created_at FROM commercial_orders WHERE tenant_id='storefront' ORDER BY created_at DESC LIMIT 100").fetchall()
    from inneros_commerce.inquiries import inbox
    from inneros_commerce.inquiry_notices import worker_state
    mail = worker_state(store)
    return {"inquiries":inbox(store),"quotes":[dict(r) for r in quotes],"orders":[dict(r) for r in orders],
            "owner_email":os.environ.get("INNEROS_COMMERCE_OWNER_EMAIL", ""),
            "notice_worker":mail,
            "inquiry_email_delivery":"active" if mail['running'] and mail['configured'] and mail['enabled'] else "not_ready",
            "email_delivery":"pending_or_unverified"}
