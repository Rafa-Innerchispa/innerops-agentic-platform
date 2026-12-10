"""Server-side auth for Commerce API (admin, ops workers, buyer order access)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from typing import Annotated

from fastapi import Header, HTTPException, Request


def _plane() -> str:
    return os.environ.get("INNEROS_COMMERCE_PLANE", "unknown").strip().lower()


def _admin_token() -> str:
    return os.environ.get("INNEROS_COMMERCE_ADMIN_TOKEN", "").strip()


def _ops_token() -> str:
    return os.environ.get("INNEROS_COMMERCE_OPS_TOKEN", "").strip() or _admin_token()


def _order_secret() -> str:
    secret = os.environ.get("INNEROS_COMMERCE_ORDER_SECRET", "").strip()
    if secret:
        return secret
    return _admin_token()


def public_tenant_allowlist() -> frozenset[str]:
    raw = os.environ.get(
        "INNEROS_COMMERCE_PUBLIC_TENANTS",
        "storefront,buyer_self_service,innerchispa,innerchispa_llc",
    )
    return frozenset(t.strip().lower() for t in raw.split(",") if t.strip())


def issue_order_access_token(*, order_id: str, tenant_id: str, buyer_email: str) -> str:
    secret = _order_secret()
    if not secret:
        return ""
    payload = f"{order_id}|{tenant_id}|{buyer_email.lower()}".encode()
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def verify_order_access_token(
    *, order_id: str, tenant_id: str, buyer_email: str, token: str
) -> bool:
    if not token or not _order_secret():
        return False
    expected = issue_order_access_token(
        order_id=order_id, tenant_id=tenant_id, buyer_email=buyer_email
    )
    return secrets.compare_digest(expected, token.strip())


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        return ""
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def _admin_candidate(request: Request | None, header_val: str | None, authorization: str | None) -> str:
    if request is not None:
        header_val = (
            header_val
            or request.headers.get("X-Commerce-Admin-Token")
            or request.headers.get("X-InnerOS-Commerce-Admin")
            or ""
        ).strip()
        authorization = authorization or request.headers.get("Authorization")
    return (header_val or _extract_bearer(authorization)).strip()


def is_admin_request(
    request: Request,
    x_commerce_admin: str | None = None,
    authorization: str | None = None,
) -> bool:
    expected = _admin_token()
    if not expected:
        return False
    candidate = _admin_candidate(request, x_commerce_admin, authorization)
    return bool(candidate and secrets.compare_digest(candidate, expected))


def is_ops_request(
    request: Request,
    x_commerce_ops: str | None = None,
    authorization: str | None = None,
) -> bool:
    if is_admin_request(request, x_commerce_admin=x_commerce_ops, authorization=authorization):
        return True
    expected = _ops_token()
    if not expected:
        return False
    header_val = (
        (x_commerce_ops or "")
        or request.headers.get("X-InnerOS-Commerce-Ops")
        or request.headers.get("X-Commerce-Ops-Token")
        or ""
    ).strip()
    bearer = _extract_bearer(authorization or request.headers.get("Authorization"))
    candidate = header_val or bearer
    return bool(candidate and secrets.compare_digest(candidate, expected))


def require_admin_token(
    x_commerce_admin_token: str | None = Header(None, alias="X-Commerce-Admin-Token"),
    x_inneros_admin: str | None = Header(None, alias="X-InnerOS-Commerce-Admin"),
    authorization: str | None = Header(None),
) -> None:
    """FastAPI dependency — fail-closed on cloud when token missing."""
    expected = _admin_token()
    plane = _plane()
    if not expected:
        if plane in ("cloud", "prod", "production", "staging"):
            raise HTTPException(status_code=503, detail="admin_token_not_configured")
        return
    provided = (x_commerce_admin_token or x_inneros_admin or _extract_bearer(authorization)).strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="invalid_admin_token")


def require_ops_token(
    request: Request,
    x_commerce_ops: str | None = Header(None, alias="X-InnerOS-Commerce-Ops"),
    authorization: str | None = Header(None),
) -> None:
    if is_ops_request(request, x_commerce_ops=x_commerce_ops, authorization=authorization):
        return
    plane = _plane()
    if plane in ("cloud", "prod", "production", "staging"):
        raise HTTPException(status_code=401, detail="ops_auth_required")
    raise HTTPException(status_code=401, detail="ops_auth_required")


def require_admin(request: Request) -> None:
    require_admin_token(
        x_commerce_admin_token=request.headers.get("X-Commerce-Admin-Token"),
        x_inneros_admin=request.headers.get("X-InnerOS-Commerce-Admin"),
        authorization=request.headers.get("Authorization"),
    )


def require_ops(request: Request) -> None:
    if is_ops_request(request):
        return
    plane = _plane()
    if plane in ("cloud", "prod", "production", "staging"):
        raise HTTPException(status_code=401, detail="ops_auth_required")
    raise HTTPException(status_code=401, detail="ops_auth_required")


def assert_public_tenant(tenant_id: str, *, admin: bool) -> None:
    if admin:
        return
    if tenant_id.lower() not in public_tenant_allowlist():
        raise HTTPException(status_code=403, detail="tenant_not_allowed_for_public_storefront")


def buyer_may_access_order(request: Request, order: dict, tenant_id: str) -> bool:
    if is_admin_request(request):
        return True
    if order["tenant_id"] != tenant_id:
        return False
    token = request.headers.get("X-Commerce-Order-Token", "")
    return verify_order_access_token(
        order_id=order["order_id"],
        tenant_id=tenant_id,
        buyer_email=str(order.get("buyer_email") or ""),
        token=token,
    )


AdminDep = Annotated[None, Header(alias="X-InnerOS-Commerce-Admin")]
OpsDep = Annotated[None, Header(alias="X-InnerOS-Commerce-Ops")]