"""Commerce API for cloud or local edge (Vultr / AMD). Independent of MCP/Temporal."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from inneros_commerce.api import router, set_service
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STOREFRONT_DIR = _REPO_ROOT / "deploy" / "commerce-storefront"


def _cors_origins() -> list[str]:
    raw = os.environ.get("INNEROS_COMMERCE_CORS_ORIGINS", "")
    defaults = [
        "https://innerchispa.us",
        "https://www.innerchispa.us",
        "http://localhost:8765",
        "http://127.0.0.1:8765",
    ]
    extra = [o.strip() for o in raw.split(",") if o.strip()]
    return list(dict.fromkeys(defaults + extra))


def create_app() -> FastAPI:
    os.environ.setdefault("INNEROS_COMMERCE_STOREFRONT_MODE", "launch")
    db_path = os.environ.get("INNEROS_COMMERCE_DB_PATH")
    store = CommerceStore(db_path) if db_path else CommerceStore()
    set_service(CommerceService(store=store, use_owner_vault=True))

    app = FastAPI(title="InnerOS Commerce API", version="1.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    app.include_router(router)

    @app.get("/api/commerce/plane")
    def commerce_plane() -> dict[str, str]:
        plane = os.environ.get("INNEROS_COMMERCE_PLANE", "cloud")
        base = os.environ.get("INNEROS_COMMERCE_PUBLIC_BASE", "").rstrip("/")
        fallback = os.environ.get("INNEROS_COMMERCE_FALLBACK_BASE", "").rstrip("/")
        return {
            "plane": plane,
            "public_base": base,
            "fallback_base": fallback,
            "storefront_mount": "/store/" if _STOREFRONT_DIR.is_dir() else "",
        }

    if _STOREFRONT_DIR.is_dir():
        app.mount("/store", StaticFiles(directory=str(_STOREFRONT_DIR), html=True), name="store")

    return app


app = create_app()