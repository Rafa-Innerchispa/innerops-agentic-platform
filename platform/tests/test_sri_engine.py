from __future__ import annotations

import httpx
import pytest

from inneros_core_runtime import capability_gateway as gateway
from inneros_core_runtime import sri_engine
from inneros_core_runtime import pool_agent_runners


def _payload() -> dict:
    return {
        "fechaEmision": "21/12/2026",
        "emisor": {"ruc": "0992418575001"},
        "comprador": {"identificacion": "1710034065"},
        "detalles": [],
        "pagos": [],
    }


def test_active_backend_defaults_to_contifico_coexistence(monkeypatch):
    monkeypatch.setattr(sri_engine, "INNEROS_BILLING_BACKEND", "contifico")
    assert sri_engine.active_backend() == "contifico"

    monkeypatch.setattr(sri_engine, "INNEROS_BILLING_BACKEND", "invalid")
    assert sri_engine.active_backend() == "contifico"

    monkeypatch.setattr(sri_engine, "INNEROS_BILLING_BACKEND", "inneros_sri_engine")
    assert sri_engine.active_backend() == "inneros_sri_engine"


def test_status_wraps_engine_health(monkeypatch):
    def fake_request(method, url, **kwargs):
        assert method == "GET"
        assert url == "https://example.test/facturacion/status"
        assert kwargs["timeout"] == sri_engine.DEFAULT_TIMEOUT
        return httpx.Response(200, json={"success": True}, request=httpx.Request(method, url))

    monkeypatch.setattr(sri_engine, "INNEROS_SRI_ENGINE_URL", "https://example.test/facturacion")
    monkeypatch.setattr(sri_engine.httpx, "request", fake_request)
    result = sri_engine.status()
    assert result["ok"] is True
    assert result["base_url"] == "https://example.test/facturacion"
    assert result["engine_status"]["success"] is True


def test_preview_rejects_unknown_and_missing_fields():
    bad = _payload()
    bad["password"] = "secret"
    result = sri_engine.preview_factura(bad)
    assert result["ok"] is False
    assert result["error"] == "preview_unknown_fields:password"

    incomplete = _payload()
    incomplete.pop("pagos")
    result = sri_engine.preview_factura(incomplete)
    assert result["ok"] is False
    assert result["error"] == "preview_missing_fields:pagos"


def test_preview_uses_authenticated_engine_call(monkeypatch):
    calls: list[dict] = []

    def fake_request(method, url, **kwargs):
        calls.append({"method": method, "url": url, "kwargs": kwargs})
        return httpx.Response(200, json={"xml": "<factura/>"}, request=httpx.Request(method, url))

    monkeypatch.setattr(sri_engine, "INNEROS_SRI_ENGINE_URL", "https://example.test/facturacion")
    monkeypatch.setattr(sri_engine, "_access_token", lambda: "engine-token")
    monkeypatch.setattr(sri_engine.httpx, "request", fake_request)
    result = sri_engine.preview_factura(_payload())
    assert result["ok"] is True
    assert result["xml"] == "<factura/>"
    assert result["xml_length"] == len("<factura/>")
    assert result["submitted"] is False
    assert result["signed"] is False
    assert calls[0]["kwargs"]["headers"]["Authorization"] == "Bearer engine-token"
    assert calls[0]["url"] == "https://example.test/facturacion/sri/preview/factura"


def test_preview_fails_closed_without_credentials(monkeypatch):
    monkeypatch.setattr(sri_engine, "INNEROS_SRI_ENGINE_EMAIL", "")
    monkeypatch.setattr(sri_engine, "INNEROS_SRI_ENGINE_PASSWORD", "")
    monkeypatch.setattr(sri_engine, "_vault_secret", lambda key: "")
    result = sri_engine.preview_factura(_payload())
    assert result["ok"] is False
    assert result["error"] == "sri_engine_credentials_missing"


def test_emit_factura_requires_all_gates(monkeypatch):
    result = sri_engine.emit_factura(_payload(), owner_approved=True, approved_by="RAFAEL", idempotency_key="idem")
    assert result["ok"] is False
    assert result["error"] == "sri_engine_emit_disabled"

    monkeypatch.setattr(sri_engine, "INNEROS_SRI_ENGINE_EMIT_ENABLED", True)
    result = sri_engine.emit_factura(_payload(), owner_approved=False, approved_by="", idempotency_key="")
    assert result["ok"] is False
    assert result["error"] == "sri_engine_owner_approval_required"

    result = sri_engine.emit_factura(_payload(), owner_approved=True, approved_by="", idempotency_key="")
    assert result["ok"] is False
    assert result["error"] == "sri_engine_approver_required"

    result = sri_engine.emit_factura(_payload(), owner_approved=True, approved_by="RAFAEL", idempotency_key="")
    assert result["ok"] is False
    assert result["error"] == "sri_engine_idempotency_key_required"

    result = sri_engine.emit_factura(
        _payload(),
        owner_approved=True,
        approved_by="RAFAEL",
        idempotency_key="stable-key",
    )
    assert result["ok"] is False
    assert result["error"] == "sri_engine_idempotency_contract_not_supported"


def test_capabilities_are_registered():
    expected = {
        "sri.engine.status.v1",
        "sri.engine.preview.v1",
        "sri.engine.comprobantes.list.v1",
        "sri.engine.comprobante.get.v1",
        "sri.engine.comprobante.xml.v1",
        "sri.engine.emit.v1",
    }
    assert expected.issubset(gateway._CAPABILITY_REGISTRY.keys())

    emit_manifest = gateway._CAPABILITY_REGISTRY["sri.engine.emit.v1"]
    assert emit_manifest["risk_class"] == "high"
    assert emit_manifest["mode"] == "mutation"
    assert "ralfia:write" in emit_manifest["required_scopes"]


def test_ag10_json_message_routes_to_engine_preview(monkeypatch):
    def fake_preview(payload):
        assert payload == _payload()
        return {"ok": True, "xml": "<factura/>", "xml_length": 10}

    monkeypatch.setattr(sri_engine, "preview_factura", fake_preview)
    result = pool_agent_runners.run_ag10(__import__("json").dumps(_payload()))
    assert result["ok"] is True
    assert result["agent_id"] == "AG-10"
    assert result["xml"] == "<factura/>"


def test_ag10_invalid_json_is_rejected():
    result = pool_agent_runners.run_ag10("{invalid")
    assert result["ok"] is False
    assert result["error"].startswith("invalid_json:")
