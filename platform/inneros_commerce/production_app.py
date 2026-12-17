"""Commerce API for cloud or local edge (Vultr / AMD). Independent of MCP/Temporal."""

from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from inneros_commerce.api import get_service, router, set_service
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STOREFRONT_DIR = _REPO_ROOT / "deploy" / "commerce-storefront"

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_READONLY_EXEMPT_POST_PATHS = frozenset({"/api/commerce/finance/quote", "/api/commerce/stripe/receipt"})
_STRICT_RATELIMIT_PATHS = (
    "/api/commerce/admin/session",
    "/api/commerce/orders",
    "/api/commerce/quotes",
    "/api/commerce/inquiries",
    "/api/commerce/carts/checkout",
    "/api/commerce/stripe/checkout",
    "/api/commerce/stripe/payment-link",
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _commerce_role() -> str:
    return os.environ.get("INNEROS_COMMERCE_ROLE", "primary").strip().lower() or "primary"


def _write_enabled() -> bool:
    role = _commerce_role()
    default_write = role != "backup_readonly"
    return _env_bool("INNEROS_COMMERCE_WRITE_ENABLED", default_write) and role != "backup_readonly"


def _cors_origins() -> list[str]:
    plane = os.environ.get("INNEROS_COMMERCE_PLANE", "unknown").strip().lower()
    raw = os.environ.get("INNEROS_COMMERCE_CORS_ORIGINS", "")
    defaults = [
        "https://innerchispa.us",
        "https://www.innerchispa.us",
        "https://commerce.innerchispa.us",
        "https://pcdoctor.ai", "https://www.pcdoctor.ai",
        "https://creatorcore.ai", "https://www.creatorcore.ai",
    ]
    if plane != "cloud":
        defaults.extend(["http://localhost:8765", "http://127.0.0.1:8765"])
    extra = [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
    return list(dict.fromkeys(defaults + extra))


def _trusted_proxy_networks() -> tuple[ipaddress._BaseNetwork, ...]:
    raw = os.environ.get("INNEROS_COMMERCE_TRUSTED_PROXIES", "127.0.0.1/32,::1/128")
    nets: list[ipaddress._BaseNetwork] = []
    for item in raw.split(","):
        token = item.strip()
        if not token:
            continue
        try:
            nets.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            continue
    return tuple(nets)


def _is_trusted_proxy(peer_ip: str, nets: tuple[ipaddress._BaseNetwork, ...]) -> bool:
    if not peer_ip or not nets:
        return False
    try:
        addr = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False
    return any(addr in net for net in nets)


def _client_ip(request: Request, trusted_nets: tuple[ipaddress._BaseNetwork, ...]) -> str:
    peer_ip = request.client.host if request.client else ""
    if _env_bool("INNEROS_COMMERCE_TRUST_PROXY", True) and _is_trusted_proxy(peer_ip, trusted_nets):
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            # Walk from right to left and return first non-trusted hop (or leftmost if all trusted)
            hops = [h.strip() for h in fwd.split(",") if h.strip()]
            for hop in reversed(hops):
                if not _is_trusted_proxy(hop, trusted_nets):
                    return hop
            if hops:
                return hops[0]
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    return peer_ip or "unknown"


class _SlidingWindowRateLimiter:
    """In-process per-IP sliding-window rate limiter (60s window)."""

    def __init__(self, general_rpm: int = 120, strict_rpm: int = 20) -> None:
        self.general_rpm = max(1, general_rpm)
        self.strict_rpm = max(1, strict_rpm)
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, strict: bool = False) -> tuple[bool, int]:
        limit = self.strict_rpm if strict else self.general_rpm
        bucket_key = f"{'strict' if strict else 'gen'}:{key}"
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            q = self._buckets[bucket_key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(60.0 - (now - q[0])) + 1)
                return False, retry_after
            q.append(now)
            return True, 0


def create_app() -> FastAPI:
    os.environ.setdefault("INNEROS_COMMERCE_STOREFRONT_MODE", "launch")
    db_path = os.environ.get("INNEROS_COMMERCE_DB_PATH")
    store = CommerceStore(db_path) if db_path else CommerceStore()
    set_service(CommerceService(store=store, use_owner_vault=True))

    app = FastAPI(title="InnerOS Commerce API", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None)
    general_rpm = int(os.environ.get("INNEROS_COMMERCE_RATE_LIMIT_RPM", "120"))
    strict_rpm = int(os.environ.get("INNEROS_COMMERCE_STRICT_RATE_LIMIT_RPM", "20"))
    limiter = _SlidingWindowRateLimiter(general_rpm=general_rpm, strict_rpm=strict_rpm)
    trusted_nets = _trusted_proxy_networks()

    @app.middleware("http")
    async def commerce_security_and_guard(request: Request, call_next):
        path = request.url.path

        # 1. Single-writer / read-only backup guard across ALL state-mutating endpoints
        if (
            request.method in _MUTATING_METHODS
            and path.startswith("/api/commerce/")
            and path not in _READONLY_EXEMPT_POST_PATHS
        ):
            if not _write_enabled():
                return JSONResponse(
                    status_code=503,
                    content={
                        "ok": False,
                        "error": "read_only_backup_node",
                        "role": _commerce_role(),
                        "detail": "This node is in read-only backup/standby mode and cannot accept state-mutating operations.",
                    },
                )

        # 2. Per-IP rate limiting (skip health/readyz probes; trust forwarded headers only from trusted proxies)
        if path not in ("/api/commerce/health", "/api/commerce/readyz", "/api/commerce/plane"):
            ip = _client_ip(request, trusted_nets)
            strict = request.method == "POST" and any(path.startswith(p) for p in _STRICT_RATELIMIT_PATHS)
            allowed, retry_after = limiter.allow(ip, strict=strict)
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                    content={"ok": False, "error": "rate_limit_exceeded", "retry_after": retry_after},
                )

        response = await call_next(request)

        # 3. Security headers
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if path.startswith("/api/commerce/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if os.environ.get("INNEROS_COMMERCE_PLANE", "").strip().lower() == "cloud":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-Commerce-Admin-Token",
            "X-InnerOS-Commerce-Admin",
            "X-InnerOS-Commerce-Ops",
            "X-Commerce-Ops-Token",
            "X-Commerce-Order-Token",
            "Stripe-Signature",
        ],
    )
    app.include_router(router)

    @app.get("/api/commerce/readyz")
    def commerce_readyz():
        try:
            svc = get_service()
            svc.store._conn.execute("SELECT 1").fetchone()
            return {
                "ok": True,
                "plane": os.environ.get("INNEROS_COMMERCE_PLANE", "unknown"),
                "role": _commerce_role(),
                "write_enabled": _write_enabled(),
                "catalog_skus": len(svc.catalog._items),
                "datafast_enabled": False,
            }
        except Exception as exc:
            return JSONResponse(status_code=503, content={"ok": False, "error": f"db_unready:{exc}"})

    @app.get("/api/commerce/plane")
    def plane_info() -> dict[str, object]:
        return {
            "source_sha": os.environ.get("INNEROS_COMMERCE_SOURCE_SHA", "unknown"),
            "plane": os.environ.get("INNEROS_COMMERCE_PLANE", "local"),
            "role": _commerce_role(),
            "write_enabled": _write_enabled(),
            "datafast_enabled": False,
            "environment_separation": "test_and_live_isolated",
            "public_base": os.environ.get("INNEROS_COMMERCE_PUBLIC_BASE", ""),
            "fallback_base": os.environ.get("INNEROS_COMMERCE_FALLBACK_BASE", ""),
            "cors_origins": _cors_origins(),
        }

    admin_dir = _REPO_ROOT / "deploy" / "commerce-admin"
    if admin_dir.is_dir():
        app.mount("/api/commerce/admin/panel", StaticFiles(directory=str(admin_dir), html=True), name="commerce-admin")

    if _STOREFRONT_DIR.is_dir():
        app.mount("/store", StaticFiles(directory=str(_STOREFRONT_DIR), html=True), name="storefront")

    return app


app = create_app()
