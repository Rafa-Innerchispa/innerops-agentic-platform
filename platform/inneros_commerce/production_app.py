"""Commerce API for cloud or local edge (Vultr / AMD). Independent of MCP/Temporal."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

from inneros_commerce.api import router, set_service
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore

def _cors_origins() -> list[str]:
    raw = os.environ.get("INNEROS_COMMERCE_CORS_ORIGINS", "")
    defaults = [
        "https://innerchispa.us",
        "https://www.innerchispa.us",
        "https://pcdoctor.ai",
        "https://www.pcdoctor.ai",
        "https://creatorcore.ai",
        "https://www.creatorcore.ai",
    ]
    extra = [o.strip() for o in raw.split(",") if o.strip()]
    return list(dict.fromkeys(defaults + extra))


def create_app() -> FastAPI:
    db_path = os.environ.get("INNEROS_COMMERCE_DB_PATH")
    store = CommerceStore(db_path) if db_path else CommerceStore()
    # Dedicated commerce database. Never import the local operational vault or
    # connect this quote-only deployment to Access One's database or devices.
    store.set_payments_enabled(False)
    set_service(CommerceService(store=store, use_owner_vault=False))

    app = FastAPI(title="InnerOS Commerce API", version="1.0.0", docs_url=None,
                  redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def quote_only_boundary(request, call_next):
        """Expose approved catalog reads only, pending the existing checkout hardening.

        CORS is not authorization. In particular, never expose the original
        admin, order, entitlement, or private-catalog routes on a public host.
        This boundary is intentionally not bypassable with a frontend flag.
        """
        path = request.url.path
        public = path in ("/api/commerce/health", "/api/commerce/plane")
        if path in ("/api/commerce/catalog/ent_innerchispa",
                    "/api/commerce/catalog/ent_pcdoctor"):
            # Reject duplicated/ambiguous arguments too. The backend's browse
            # flag intentionally includes drafts and is never public here.
            query = request.query_params
            public = all(k == "public_only" and v.lower() == "true"
                         for k, v in query.multi_items())
            if not public:
                return JSONResponse({"detail": "public_catalog_only"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") or not public:
            return JSONResponse({"detail": "quote_only_deployment"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_headers=["Accept", "Content-Type"],
    )
    app.include_router(router)

    @app.get("/api/commerce/plane")
    def commerce_plane() -> dict[str, Any]:
        plane = os.environ.get("INNEROS_COMMERCE_PLANE", "cloud")
        base = os.environ.get("INNEROS_COMMERCE_PUBLIC_BASE", "").rstrip("/")
        return {
            "plane": plane,
            "public_base": base,
            "mode": "quote_only",
            "checkout_enabled": False,
            "source_sha": os.environ.get("INNEROS_COMMERCE_SOURCE_SHA", "unknown"),
        }

    return app


app = create_app()
