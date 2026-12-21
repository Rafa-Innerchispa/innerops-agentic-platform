"""Client for the private InnerOS SRI facturación engine.

The engine is a separate NestJS service that owns XML generation, XAdES-BES
signing and the SOAP conversation with SRI. This module intentionally does
not duplicate those responsibilities: it provides a typed, fail-closed
bridge for InnerOS agents and keeps Contifico available as a coexistence
backend during migration.
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

from inneros_core_runtime.settings import (
    INNEROS_BILLING_BACKEND,
    INNEROS_SRI_ENGINE_EMAIL,
    INNEROS_SRI_ENGINE_EMIT_ENABLED,
    INNEROS_SRI_ENGINE_PASSWORD,
    INNEROS_SRI_ENGINE_URL,
)

DEFAULT_TIMEOUT = 45.0
TOKEN_SAFETY_SECONDS = 60
_TOKEN_CACHE: dict[str, Any] = {"access_token": "", "expires_at": 0.0}

_PREVIEW_FIELDS = frozenset(
    {
        "ambiente",
        "tipoEmision",
        "fechaEmision",
        "secuencial",
        "emisor",
        "comprador",
        "detalles",
        "pagos",
        "infoAdicional",
        "guiaRemision",
    }
)


def base_url() -> str:
    return INNEROS_SRI_ENGINE_URL.rstrip("/")


def active_backend() -> str:
    """Return configured preference; per-tenant commercial routing is not wired yet."""
    backend = INNEROS_BILLING_BACKEND.strip().lower()
    return backend if backend in {"contifico", "inneros_sri_engine"} else "contifico"


def _vault_secret(key: str) -> str:
    try:
        from inneros_core_runtime import owner_vault

        result = owner_vault.get_owner_credential(
            key,
            category="sri_engine",
            reveal=True,
            actor="RAFAEL",
        )
        if result.get("ok"):
            return str(result.get("secret") or "").strip()
    except Exception:
        pass
    return ""


def _credentials() -> tuple[str, str]:
    email = (INNEROS_SRI_ENGINE_EMAIL or os.getenv("INNEROS_SRI_ENGINE_EMAIL", "")).strip()
    password = (INNEROS_SRI_ENGINE_PASSWORD or os.getenv("INNEROS_SRI_ENGINE_PASSWORD", "")).strip()
    if not email:
        email = _vault_secret("service_email")
    if not password:
        password = _vault_secret("service_password")
    return email, password


def auth_status() -> dict[str, Any]:
    email, password = _credentials()
    return {
        "ok": True,
        "base_url": base_url(),
        "backend_preference": active_backend(),
        "per_tenant_router_enabled": False,
        "credentials_configured": bool(email and password),
        "emit_enabled": INNEROS_SRI_ENGINE_EMIT_ENABLED,
        "coexistence": {
            "contifico": True,
            "inneros_sri_engine": True,
        },
    }


def _clear_token() -> None:
    _TOKEN_CACHE.update({"access_token": "", "expires_at": 0.0})


def _login() -> str:
    email, password = _credentials()
    if not email or not password:
        raise RuntimeError("sri_engine_credentials_missing")
    response = httpx.post(
        f"{base_url()}/auth/login",
        json={"email": email, "password": password},
        timeout=DEFAULT_TIMEOUT,
    )
    if response.status_code != 200:
        raise RuntimeError(f"sri_engine_auth_failed:{response.status_code}")
    data = response.json()
    token = str(data.get("accessToken") or "")
    expires_in = int(data.get("expiresIn") or 0)
    if not token or expires_in <= TOKEN_SAFETY_SECONDS:
        raise RuntimeError("sri_engine_auth_response_invalid")
    _TOKEN_CACHE.update(
        {
            "access_token": token,
            "expires_at": time.time() + max(0, expires_in - TOKEN_SAFETY_SECONDS),
        }
    )
    return token


def _access_token() -> str:
    token = str(_TOKEN_CACHE.get("access_token") or "")
    expires_at = float(_TOKEN_CACHE.get("expires_at") or 0.0)
    if token and expires_at > time.time():
        return token
    return _login()


def _request(
    method: str,
    path: str,
    *,
    authenticated: bool = False,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    headers = {"Accept": "application/json"}
    if json_body is not None:
        headers["Content-Type"] = "application/json"
    if authenticated:
        headers["Authorization"] = f"Bearer {_access_token()}"
    return httpx.request(
        method,
        f"{base_url()}/{path.lstrip('/')}",
        headers=headers,
        json=json_body,
        params=params,
        timeout=DEFAULT_TIMEOUT,
    )


def _safe_error(response: httpx.Response, action: str) -> dict[str, Any]:
    if response.status_code == 401:
        _clear_token()
    return {
        "ok": False,
        "error": f"sri_engine_{action}_failed",
        "status": response.status_code,
    }


def status() -> dict[str, Any]:
    try:
        response = _request("GET", "/status")
    except httpx.HTTPError:
        return {"ok": False, "error": "sri_engine_unavailable"}
    if response.status_code != 200:
        return _safe_error(response, "status")
    data = response.json()
    return {
        "ok": True,
        "base_url": base_url(),
        "engine_status": data,
        "auth": auth_status(),
    }


def _clean_preview_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("payload_dict_required")
    unknown = set(payload) - _PREVIEW_FIELDS
    if unknown:
        raise ValueError(f"preview_unknown_fields:{','.join(sorted(unknown))}")
    required = {"fechaEmision", "emisor", "comprador", "detalles", "pagos"}
    missing = required - set(payload)
    if missing:
        raise ValueError(f"preview_missing_fields:{','.join(sorted(missing))}")
    return payload


def preview_factura(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        body = _clean_preview_payload(payload)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        response = _request(
            "POST",
            "/sri/preview/factura",
            authenticated=True,
            json_body=body,
        )
    except httpx.HTTPError:
        return {"ok": False, "error": "sri_engine_unavailable"}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    if response.status_code != 200:
        return _safe_error(response, "preview")
    data = response.json()
    xml = str(data.get("xml") or "")
    if not xml:
        return {"ok": False, "error": "sri_engine_preview_empty"}
    return {
        "ok": True,
        "xml": xml,
        "xml_length": len(xml),
        "base_url": base_url(),
        "submitted": False,
        "signed": False,
    }


def list_comprobantes(
    *,
    page: int = 1,
    limit: int = 20,
    estado: str | None = None,
    tipo_comprobante: str | None = None,
    ruc_emisor: str | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"page": max(1, int(page)), "limit": max(1, min(200, int(limit)))}
    if estado:
        params["estado"] = str(estado).strip()
    if tipo_comprobante:
        params["tipoComprobante"] = str(tipo_comprobante).strip()
    if ruc_emisor:
        params["rucEmisor"] = str(ruc_emisor).strip()
    try:
        response = _request("GET", "/sri/comprobantes", authenticated=True, params=params)
    except httpx.HTTPError:
        return {"ok": False, "error": "sri_engine_unavailable"}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    if response.status_code != 200:
        return _safe_error(response, "list")
    return {"ok": True, "result": response.json(), "base_url": base_url()}


def get_comprobante(clave_acceso: str) -> dict[str, Any]:
    clave = str(clave_acceso or "").strip()
    if len(clave) != 49 or not clave.isdigit():
        return {"ok": False, "error": "clave_acceso_invalid"}
    try:
        response = _request("GET", f"/sri/comprobantes/{clave}", authenticated=True)
    except httpx.HTTPError:
        return {"ok": False, "error": "sri_engine_unavailable"}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    if response.status_code != 200:
        return _safe_error(response, "get")
    return {"ok": True, "comprobante": response.json(), "base_url": base_url()}


def get_comprobante_xml(clave_acceso: str) -> dict[str, Any]:
    clave = str(clave_acceso or "").strip()
    if len(clave) != 49 or not clave.isdigit():
        return {"ok": False, "error": "clave_acceso_invalid"}
    try:
        response = _request("GET", f"/sri/comprobantes/{clave}/xml", authenticated=True)
    except httpx.HTTPError:
        return {"ok": False, "error": "sri_engine_unavailable"}
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    if response.status_code != 200:
        return _safe_error(response, "xml")
    xml = response.text
    if not xml:
        return {"ok": False, "error": "sri_engine_xml_empty"}
    return {
        "ok": True,
        "xml": xml,
        "xml_length": len(xml),
        "base_url": base_url(),
    }


def emit_factura(
    payload: dict[str, Any],
    *,
    owner_approved: bool = False,
    approved_by: str = "",
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Fail-closed FAC bridge.

    A real fiscal emission requires three independent gates:
    ``INNEROS_SRI_ENGINE_EMIT_ENABLED``, explicit owner approval and an
    idempotency key. This remains disabled until the P12 certificate and the
    SRI test-environment validation are complete.
    """
    if not INNEROS_SRI_ENGINE_EMIT_ENABLED:
        return {"ok": False, "error": "sri_engine_emit_disabled"}
    if not owner_approved:
        return {"ok": False, "error": "sri_engine_owner_approval_required"}
    if not str(approved_by or "").strip():
        return {"ok": False, "error": "sri_engine_approver_required"}
    if not str(idempotency_key or "").strip():
        return {"ok": False, "error": "sri_engine_idempotency_key_required"}
    # The standalone NestJS endpoint has no persisted idempotency contract yet.
    # Do not forward a key the server will reject via DTO validation, and do
    # not risk duplicate SRI emission on an HTTP retry. Keep this gate closed
    # until the server implements DB-backed idempotency and replay-safe results.
    return {"ok": False, "error": "sri_engine_idempotency_contract_not_supported"}
