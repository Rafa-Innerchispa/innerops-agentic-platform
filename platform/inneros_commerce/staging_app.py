"""Minimal staging app — mount Commerce API (test mode only by default)."""

from __future__ import annotations

from fastapi import FastAPI

from inneros_commerce.api import router

app = FastAPI(title="InnerOS Commerce Staging", version="0.1.0")
app.include_router(router)