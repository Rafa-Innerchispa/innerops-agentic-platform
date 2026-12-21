"""Register InnerOS SRI-engine capabilities."""

from __future__ import annotations

from typing import Any, Callable, Dict

from inneros_core_runtime import sri_engine
from inneros_core_runtime.capability_gateway import register_capability


def _manifest(
    capability_id: str,
    title: str,
    *,
    mode: str,
    risk: str,
    description: str,
    keywords: list[str],
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "capability_id": capability_id,
        "version": "1.0.0",
        "title": title,
        "domain": "sri_engine",
        "risk_class": risk,
        "mode": mode,
        "description": description,
        "keywords": keywords,
        "required_scopes": ["ralfia:read"] if mode == "read_only" else ["ralfia:write"],
    }
    if parameters:
        manifest["parameters_schema"] = parameters
    return manifest


def _preview_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    _ = context
    payload = parameters.get("payload")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload_dict_required"}
    return sri_engine.preview_factura(payload)


def _list_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    _ = context
    return sri_engine.list_comprobantes(
        page=int(parameters.get("page") or 1),
        limit=int(parameters.get("limit") or 20),
        estado=parameters.get("estado"),
        tipo_comprobante=parameters.get("tipo_comprobante"),
        ruc_emisor=parameters.get("ruc_emisor"),
    )


def _get_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    _ = context
    return sri_engine.get_comprobante(str(parameters.get("clave_acceso") or ""))


def _xml_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    _ = context
    return sri_engine.get_comprobante_xml(str(parameters.get("clave_acceso") or ""))


def _emit_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    payload = parameters.get("payload")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload_dict_required"}
    ctx = context or {}
    return sri_engine.emit_factura(
        payload,
        owner_approved=bool(parameters.get("owner_approved")) or bool(ctx.get("owner_approved")),
        approved_by=str(parameters.get("approved_by") or ctx.get("approved_by") or ""),
        idempotency_key=str(parameters.get("idempotency_key") or ""),
    )


def register_sri_engine_capabilities() -> None:
    Handler = Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]
    specs: list[tuple[dict[str, Any], Handler]] = [
        (
            _manifest(
                "sri.engine.status.v1",
                "InnerOS SRI engine status and backend routing",
                mode="read_only",
                risk="low",
                description="Health, auth configuration and active billing backend (Contifico coexistence or private SRI engine).",
                keywords=["sri", "engine", "facturacion", "status", "routing", "contifico"],
            ),
            sri_engine.status,
        ),
        (
            _manifest(
                "sri.engine.preview.v1",
                "Generate factura XML preview",
                mode="read_only",
                risk="low",
                description="Generate authenticated, non-signed, non-submitted factura XML through the private SRI engine.",
                keywords=["sri", "factura", "preview", "xml", "no submission"],
                parameters={
                    "type": "object",
                    "properties": {"payload": {"type": "object"}},
                    "required": ["payload"],
                },
            ),
            _preview_handler,
        ),
        (
            _manifest(
                "sri.engine.comprobantes.list.v1",
                "List SRI comprobantes",
                mode="read_only",
                risk="low",
                description="List comprobantes persisted by the private SRI engine.",
                keywords=["sri", "comprobantes", "facturas", "list"],
            ),
            _list_handler,
        ),
        (
            _manifest(
                "sri.engine.comprobante.get.v1",
                "Get SRI comprobante",
                mode="read_only",
                risk="low",
                description="Get one comprobante by its 49-digit clave de acceso.",
                keywords=["sri", "comprobante", "clave acceso", "get"],
                parameters={
                    "type": "object",
                    "properties": {"clave_acceso": {"type": "string"}},
                    "required": ["clave_acceso"],
                },
            ),
            _get_handler,
        ),
        (
            _manifest(
                "sri.engine.comprobante.xml.v1",
                "Download authorized SRI XML",
                mode="read_only",
                risk="low",
                description="Download the authorized XML for a comprobante by clave de acceso.",
                keywords=["sri", "comprobante", "xml", "autorizado"],
                parameters={
                    "type": "object",
                    "properties": {"clave_acceso": {"type": "string"}},
                    "required": ["clave_acceso"],
                },
            ),
            _xml_handler,
        ),
        (
            _manifest(
                "sri.engine.emit.v1",
                "Emit fiscal factura (owner-gated)",
                mode="mutation",
                risk="high",
                description="Fail-closed FAC bridge. Requires engine emission flag, explicit owner approval and idempotency key.",
                keywords=["sri", "fac", "emit", "fiscal", "owner approval"],
                parameters={
                    "type": "object",
                    "properties": {
                        "payload": {"type": "object"},
                        "owner_approved": {"type": "boolean"},
                        "approved_by": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                    },
                    "required": ["payload", "owner_approved", "approved_by", "idempotency_key"],
                },
            ),
            _emit_handler,
        ),
    ]
    for manifest, handler in specs:
        register_capability(manifest, handler)
