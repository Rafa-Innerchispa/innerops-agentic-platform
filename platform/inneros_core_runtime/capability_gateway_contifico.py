"""Register Contífico MCP capabilities (contifico.*.v1)."""

from __future__ import annotations

from typing import Any, Callable, Dict

from inneros_core_runtime.capability_gateway import register_capability
from inneros_core_runtime import contifico_billing as bill
from inneros_core_runtime import contifico_accounting_sync as acct
from inneros_core_runtime import contifico_operations as ops
from inneros_core_runtime import contifico_statement_bridge as statements
from inneros_core_runtime import contifico_quote_invoice as quote_invoice
from inneros_core_runtime import sri_received_ingest as sri_ingest


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_ENTITY_PROP = {"type": "string", "default": "pcdoctor", "description": "Entidad Contifico: pcdoctor, domotika o innerchispa."}
_MUTATION_CONTROL_PROPS = {
    "dry_run": {"type": "boolean", "default": True, "description": "true = solo vista previa; false = escritura real."},
    "owner_approved": {"type": "boolean", "default": False},
    "approved_by": {"type": "string", "description": "Actor que aprueba la escritura real."},
    "idempotency_key": {"type": "string", "description": "Clave única obligatoria para escrituras reales."},
    "entity_id": _ENTITY_PROP,
}
_SALE_LINE_SCHEMA = {
    "type": "array",
    "minItems": 1,
    "description": "Líneas a facturar. producto_id/precio/porcentaje_iva deben salir del catálogo real; costo_unitario es obligatorio solo si falta stock y allow_pre_purchase=true.",
    "items": {
        "type": "object",
        "properties": {
            "producto_id": {"type": "string", "description": "ID de producto en Contifico (obtener con contifico.item.search.v1)."},
            "cantidad": {"type": "number", "exclusiveMinimum": 0},
            "precio": {"type": "number", "minimum": 0, "description": "Precio unitario de venta."},
            "porcentaje_iva": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Tarifa de IVA confirmada por línea (ej. 0, 5, 8, 12, 15)."},
            "descripcion": {"type": "string"},
            "costo_unitario": {"type": "number", "minimum": 0, "description": "Costo de compra explícito para provisión de stock; nunca se inventa."},
        },
        "required": ["producto_id", "cantidad", "precio", "porcentaje_iva"],
    },
}


def _wrap(fn: Callable[..., dict[str, Any]]) -> Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]:
    def handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        _ = context
        return fn(**parameters)

    return handler


def _customer_create_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    _ = context
    payload = parameters.get("payload") if isinstance(parameters.get("payload"), dict) else parameters
    return bill.customer_create(payload, allow_duplicate=bool(parameters.get("allow_duplicate")), entity_id=parameters.get("entity_id"))


def _invoice_draft_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    _ = context
    return bill.invoice_draft(
        persona_id=str(parameters.get("persona_id") or ""),
        lines=list(parameters.get("lines") or []),
        descripcion=str(parameters.get("descripcion") or ""),
        dry_run=bool(parameters.get("dry_run")),
        idempotency_key=str(parameters.get("idempotency_key") or "") or None,
        entity_id=parameters.get("entity_id"),
    )


def _invoice_create_handler(parameters: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    ctx = context or {}
    return bill.invoice_create(
        persona_id=str(parameters.get("persona_id") or ""),
        lines=list(parameters.get("lines") or []),
        owner_approved=bool(parameters.get("owner_approved") or ctx.get("owner_approved")),
        approved_by=str(parameters.get("approved_by") or ctx.get("approved_by") or "") or None,
        idempotency_key=str(parameters.get("idempotency_key") or "") or None,
        dry_run=bool(parameters.get("dry_run")),
        entity_id=parameters.get("entity_id"),
    )


def _manifest(
    capability_id: str,
    title: str,
    *,
    mode: str,
    risk: str,
    description: str,
    keywords: list[str],
    parameters_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "capability_id": capability_id,
        "version": "1.0.0",
        "title": title,
        "domain": "contifico",
        "risk_class": risk,
        "mode": mode,
        "description": description,
        "keywords": keywords,
        "parameters_schema": parameters_schema or _schema({}),
        "required_scopes": ["ralfia:read"] if mode == "read_only" else ["ralfia:write"],
    }


def register_contifico_capabilities() -> None:
    Handler = Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]
    specs: list[tuple[dict[str, Any], Handler]] = [
        (
            _manifest(
                "contifico.connection.status.v1",
                "Contifico connection status",
                mode="read_only",
                risk="low",
                description="API connectivity per entity (pcdoctor, domotika/innerchispa). Omit entity_id to list all.",
                keywords=["contifico", "connection", "status", "api"],
            ),
            bill.connection_status,
        ),
        (
            _manifest(
                "contifico.customer.search.v1",
                "Search Contifico customers",
                mode="read_only",
                risk="low",
                description="Search persona by cédula, RUC, email or name.",
                keywords=["contifico", "customer", "persona", "search"],
                parameters_schema=_schema(
                    {
                        "query": {"type": "string"},
                        "cedula": {"type": "string"},
                        "ruc": {"type": "string"},
                        "email": {"type": "string"},
                        "max_pages": {"type": "integer", "default": 40},
                        "page_size": {"type": "integer", "default": 50},
                        "entity_id": _ENTITY_PROP,
                    }
                ),
            ),
            bill.customer_search,
        ),
        (
            _manifest(
                "contifico.customer.get.v1",
                "Get Contifico customer",
                mode="read_only",
                risk="low",
                description="Fetch persona by persona_id.",
                keywords=["contifico", "customer", "get"],
                parameters_schema=_schema(
                    {
                        "persona_id": {"type": "string"},
                        "entity_id": _ENTITY_PROP,
                    },
                    ["persona_id"],
                ),
            ),
            bill.customer_get,
        ),
        (
            _manifest(
                "contifico.customer.create.v1",
                "Create Contifico customer",
                mode="mutation",
                risk="medium",
                description="Create persona with duplicate guard.",
                keywords=["contifico", "customer", "create"],
                parameters_schema=_schema(
                    {
                        "razon_social": {"type": "string"},
                        "ruc": {"type": "string"},
                        "cedula": {"type": "string"},
                        "email": {"type": "string", "description": "Obligatorio en Contifico v2."},
                        "direccion": {"type": "string"},
                        "telefonos": {"type": "string"},
                        "tipo": {"type": "string", "enum": ["N", "J", "I", "P"]},
                        "es_proveedor": {"type": "boolean"},
                        "allow_duplicate": {"type": "boolean", "default": False},
                        "entity_id": _ENTITY_PROP,
                    },
                    ["razon_social", "email"],
                ),
            ),
            _customer_create_handler,
        ),
        (
            _manifest(
                "contifico.item.search.v1",
                "Search products/services",
                mode="read_only",
                risk="low",
                description="Search local catalog and live product API.",
                keywords=["contifico", "product", "item", "service"],
                parameters_schema=_schema(
                    {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "default": 20},
                        "entity_id": _ENTITY_PROP,
                    }
                ),
            ),
            bill.item_search,
        ),
        (
            _manifest(
                "contifico.invoice.draft.v1",
                "Create non-fiscal draft (COT)",
                mode="mutation",
                risk="medium",
                description="Create COT cotización borrador (electronico=false).",
                keywords=["contifico", "draft", "cot", "prefactura"],
                parameters_schema=_schema(
                    {
                        "persona_id": {"type": "string"},
                        "lines": _SALE_LINE_SCHEMA,
                        "descripcion": {"type": "string"},
                        "dry_run": {"type": "boolean", "default": False},
                        "idempotency_key": {"type": "string"},
                        "entity_id": _ENTITY_PROP,
                    },
                    ["persona_id", "lines"],
                ),
            ),
            _invoice_draft_handler,
        ),
        (
            _manifest(
                "contifico.invoice.create.v1",
                "Create fiscal invoice (FAC)",
                mode="mutation",
                risk="high",
                description="FAC emit — requires owner approval and CONTIFICO_FISCAL_EMIT_ENABLED.",
                keywords=["contifico", "invoice", "fac", "fiscal"],
                parameters_schema=_schema(
                    {
                        "persona_id": {"type": "string", "description": "ID de cliente en Contifico."},
                        "lines": _SALE_LINE_SCHEMA,
                        "owner_approved": {"type": "boolean"},
                        "approved_by": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                        "dry_run": {"type": "boolean", "default": False},
                        "entity_id": _ENTITY_PROP,
                    },
                    ["persona_id", "lines", "owner_approved", "approved_by"],
                ),
            ),
            _invoice_create_handler,
        ),
        (
            _manifest(
                "contifico.invoice.get.v1",
                "Get invoice/document",
                mode="read_only",
                risk="low",
                description="Fetch document by Contifico id.",
                keywords=["contifico", "invoice", "get"],
            ),
            bill.invoice_get,
        ),
        (
            _manifest(
                "contifico.invoice.status.v1",
                "Invoice authorization status",
                mode="read_only",
                risk="low",
                description="Document estado/autorizacion.",
                keywords=["contifico", "status", "sri"],
            ),
            bill.invoice_status,
        ),
        (
            _manifest(
                "contifico.accounting.status.v1",
                "Contifico accounting mirror status",
                mode="read_only",
                risk="low",
                description="Mongo counts per entity: documents, personas, ledger, chart.",
                keywords=["contifico", "accounting", "ledger", "entity"],
            ),
            acct.accounting_entities_status,
        ),
        (
            _manifest(
                "contifico.document.search_ruc.v1",
                "Search historical documents by RUC in Mongo mirror",
                mode="read_only",
                risk="low",
                description="Lookup Contifico documents already mirrored in Mongo by RUC. No API write.",
                keywords=["contifico", "ruc", "historico", "documentos"],
                parameters_schema=_schema(
                    {
                        "ruc": {"type": "string"},
                        "entity_id": _ENTITY_PROP,
                        "limit": {"type": "integer", "default": 20},
                    },
                    ["ruc"],
                ),
            ),
            bill.search_documents_by_ruc,
        ),
        (
            _manifest(
                "contifico.accounting.sync.v1",
                "Sync Contifico → Mongo ledger (per entity)",
                mode="mutation",
                risk="medium",
                description="Import documents/personas/chart for entity_id or all; optional push to ralfia_ledger_documents.",
                keywords=["contifico", "sync", "import", "accounting"],
            ),
            acct.sync_all_entities_accounting,
        ),
        (
            _manifest(
                "contifico.payment.query.v1",
                "Query document cobros",
                mode="read_only",
                risk="low",
                description="List cobros linked to document.",
                keywords=["contifico", "payment", "cobro"],
            ),
            bill.payment_query,
        ),
        (
            _manifest(
                "contifico.operations.status.v1",
                "Contifico operations status",
                mode="read_only",
                risk="low",
                description="Read-only summary: warehouses and bank accounts for the selected entity.",
                keywords=["contifico", "operations", "warehouses", "bank"],
                parameters_schema=_schema({"entity_id": _ENTITY_PROP}),
            ),
            ops.contifico_operations_status,
        ),
        (
            _manifest(
                "contifico.warehouse.list.v1",
                "List Contifico warehouses",
                mode="read_only",
                risk="low",
                description="List bodegas available for inventory movements.",
                keywords=["contifico", "warehouse", "bodega", "inventory"],
                parameters_schema=_schema({"entity_id": _ENTITY_PROP}),
            ),
            ops.warehouses_list,
        ),
        (
            _manifest(
                "contifico.bank.accounts.list.v1",
                "List Contifico bank accounts",
                mode="read_only",
                risk="low",
                description="List bank accounts for payments/reconciliation.",
                keywords=["contifico", "bank", "account", "reconciliation"],
                parameters_schema=_schema({"entity_id": _ENTITY_PROP}),
            ),
            ops.bank_accounts_list,
        ),
        (
            _manifest(
                "contifico.product.stock.v1",
                "Get product stock by warehouse",
                mode="read_only",
                risk="low",
                description="Stock breakdown for a product across warehouses.",
                keywords=["contifico", "stock", "inventory", "product"],
                parameters_schema=_schema(
                    {
                        "product_id": {"type": "string", "description": "ID de producto en Contifico."},
                        "entity_id": _ENTITY_PROP,
                    },
                    ["product_id"],
                ),
            ),
            ops.product_stock,
        ),
        (
            _manifest(
                "contifico.inventory.movement.create.v1",
                "Create inventory movement",
                mode="mutation",
                risk="high",
                description="Create ING/EGR/TRA inventory movement. Preview by default; real write requires approval + idempotency.",
                keywords=["contifico", "inventory", "movement", "ingreso", "egreso", "traslado"],
                parameters_schema=_schema(
                    {
                        "tipo": {"type": "string", "enum": ["ING", "EGR", "TRA"]},
                        "fecha": {"type": "string", "description": "DD/MM/YYYY o YYYY-MM-DD; por defecto hoy."},
                        "bodega_id": {"type": "string", "description": "ID de bodega; usar contifico.warehouse.list.v1."},
                        "descripcion": {"type": "string"},
                        "detalles": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "producto_id": {"type": "string"},
                                    "cantidad": {"type": "number", "exclusiveMinimum": 0},
                                    "precio": {"type": "number", "minimum": 0, "description": "Obligatorio para ING."},
                                    "serie": {"type": "string"},
                                },
                                "required": ["producto_id", "cantidad"],
                            },
                        },
                        "codigo": {"type": "string"},
                        "pos": {"type": "string"},
                        "bodega_destino_id": {"type": "string", "description": "Obligatorio para TRA."},
                        "generar_asiento": {"type": "boolean", "default": False},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["tipo", "bodega_id", "descripcion", "detalles"],
                ),
            ),
            ops.inventory_movement_create,
        ),
        (
            _manifest(
                "contifico.inventory.ensure_stock.v1",
                "Provision stock for invoice before purchase",
                mode="mutation",
                risk="high",
                description="Check stock and create a provisional ING for shortfalls with explicit cost. Permite facturar antes de la compra. Preview by default.",
                keywords=["contifico", "stock", "prepurchase", "invoice", "inventario", "facturar antes", "antes de compra", "precompra", "compras"],
                parameters_schema=_schema(
                    {
                        "lines": _SALE_LINE_SCHEMA,
                        "bodega_id": {"type": "string", "description": "Bodega destino; por defecto Bodega Principal."},
                        "fecha": {"type": "string"},
                        "descripcion": {"type": "string"},
                        "post_accrual": {"type": "boolean", "default": True, "description": "Crea asiento de causación: débito mercaderías en tránsito / crédito proveedores."},
                        "accrual_debit_account_id": {"type": "string", "description": "Cuenta de débito; por defecto código 1.1.3.7."},
                        "accrual_credit_account_id": {"type": "string", "description": "Cuenta de crédito; por defecto código 2.1.3.1.1."},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["lines"],
                ),
            ),
            ops.ensure_stock_for_lines,
        ),
        (
            _manifest(
                "contifico.purchase.document.create.v1",
                "Create supplier purchase document",
                mode="mutation",
                risk="high",
                description="Register a supplier FAC/LQC/etc. (tipo_registro=PRO) in Contifico v2. Preview by default.",
                keywords=["contifico", "purchase", "supplier", "compra", "proveedor", "factura"],
                parameters_schema=_schema(
                    {
                        "persona_id": {"type": "string", "description": "ID de proveedor en Contifico."},
                        "documento": {"type": "string", "description": "Número de factura/documento del proveedor."},
                        "lines": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "producto_id": {"type": "string"},
                                    "cantidad": {"type": "number", "exclusiveMinimum": 0},
                                    "precio": {"type": "number", "minimum": 0},
                                    "porcentaje_iva": {"type": "integer", "minimum": 0, "maximum": 100},
                                    "descripcion": {"type": "string"},
                                },
                                "required": ["producto_id", "cantidad", "precio", "porcentaje_iva"],
                            },
                        },
                        "fecha_emision": {"type": "string"},
                        "autorizacion": {"type": "string"},
                        "descripcion": {"type": "string"},
                        "referencia": {"type": "string"},
                        "tipo_documento": {"type": "string", "enum": sorted(ops.ALLOWED_DOCUMENT_TYPES)},
                        "estado": {"type": "string", "default": "P"},
                        "electronico": {"type": "boolean", "default": False},
                        "documento_relacionado_id": {"type": "string"},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["persona_id", "documento", "lines"],
                ),
            ),
            ops.purchase_document_create,
        ),
        (
            _manifest(
                "contifico.purchase.pending.complete.v1",
                "Complete pending purchase",
                mode="mutation",
                risk="high",
                description="Record the supplier document for a provisional purchase and report cost differences. Completar compra pendiente y diferencia de costo.",
                keywords=["contifico", "purchase", "pending", "reconcile", "compra", "completar compra", "diferencia costo", "proveedor"],
                parameters_schema=_schema(
                    {
                        "pending_purchase_id": {"type": "string", "description": "ID devuelto por contifico.inventory.ensure_stock.v1."},
                        "idempotency_key": {"type": "string", "description": "Clave de la compra pendiente si no se envía pending_purchase_id."},
                        "persona_id": {"type": "string"},
                        "documento": {"type": "string"},
                        "fecha_emision": {"type": "string"},
                        "autorizacion": {"type": "string"},
                        "descripcion": {"type": "string"},
                        "referencia": {"type": "string"},
                        "lines": _SALE_LINE_SCHEMA,
                        "dry_run": _MUTATION_CONTROL_PROPS["dry_run"],
                        "owner_approved": _MUTATION_CONTROL_PROPS["owner_approved"],
                        "approved_by": _MUTATION_CONTROL_PROPS["approved_by"],
                        "entity_id": _ENTITY_PROP,
                    },
                    ["persona_id", "documento"],
                ),
            ),
            ops.pending_purchase_complete,
        ),
        (
            _manifest(
                "contifico.invoice.pre_purchase.v1",
                "Invoice with pre-purchase stock",
                mode="mutation",
                risk="high",
                description="Stock preflight + optional provisional ING + customer invoice. Facturar antes de la compra. Preview by default; fiscal gates apply.",
                keywords=["contifico", "invoice", "prepurchase", "stock", "facturar", "facturar antes", "antes de compra", "precompra", "compra", "proveedor"],
                parameters_schema=_schema(
                    {
                        "persona_id": {"type": "string", "description": "ID de cliente en Contifico; obtener con contifico.customer.search.v1 o crear con contifico.customer.create.v1."},
                        "lines": _SALE_LINE_SCHEMA,
                        "allow_pre_purchase": {"type": "boolean", "default": False, "description": "Si hay faltante de stock, autoriza provisión provisional usando costo_unitario explícito."},
                        "bodega_id": {"type": "string", "description": "Bodega de venta; por defecto Bodega Principal."},
                        "descripcion": {"type": "string"},
                        "post_accrual": {"type": "boolean", "default": True, "description": "Crea asiento de causación para la provisión de stock antes de la compra."},
                        "accrual_debit_account_id": {"type": "string"},
                        "accrual_credit_account_id": {"type": "string"},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["persona_id", "lines"],
                ),
            ),
            ops.invoice_with_pre_purchase,
        ),
        (
            _manifest(
                "contifico.payment.create.v1",
                "Register customer collection",
                mode="mutation",
                risk="high",
                description="POST cobro on an existing customer document. Preview by default; approval + idempotency required.",
                keywords=["contifico", "payment", "cobro", "pago", "collection"],
                parameters_schema=_schema(
                    {
                        "document_id": {"type": "string", "description": "ID interno de la factura/documento de cliente."},
                        "forma_cobro": {"type": "string", "enum": sorted(ops.ALLOWED_PAYMENT_FORMS)},
                        "monto": {"type": "number", "exclusiveMinimum": 0},
                        "fecha": {"type": "string"},
                        "tipo_ping": {"type": "string", "description": "Obligatorio si forma_cobro=TC."},
                        "numero_cheque": {"type": "string"},
                        "cuenta_bancaria_id": {"type": "string", "description": "ID de cuenta bancaria; usar contifico.bank.accounts.list.v1."},
                        "numero_comprobante": {"type": "string"},
                        "lote": {"type": "string"},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["document_id", "forma_cobro", "monto"],
                ),
            ),
            ops.payment_create,
        ),
        (
            _manifest(
                "contifico.supplier_payment.create.v1",
                "Register supplier payment",
                mode="mutation",
                risk="high",
                description="Registra un pago a proveedor como asiento contable balanceado: débito cuentas por pagar / crédito banco. Vista previa por defecto.",
                keywords=["contifico", "supplier", "payment", "pago proveedor", "pago", "cuentas por pagar", "asiento"],
                parameters_schema=_schema(
                    {
                        "monto": {"type": "number", "exclusiveMinimum": 0},
                        "cuenta_bancaria_id": {"type": "string", "description": "ID de cuenta bancaria; usar contifico.bank.accounts.list.v1."},
                        "cuenta_bancaria_nombre": {"type": "string", "description": "Nombre o banco si no se envía ID."},
                        "fecha": {"type": "string"},
                        "glosa": {"type": "string"},
                        "cuenta_por_pagar_id": {"type": "string", "description": "Cuenta AP; por defecto código 2.1.3.1.1 Proveedores."},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["monto"],
                ),
            ),
            ops.supplier_payment_create,
        ),
        (
            _manifest(
                "contifico.invoice.quote.preflight.v1",
                "Preflight invoice from approved quote",
                mode="read_only",
                risk="low",
                description="Resuelve una cotización aprobada y devuelve faltantes estructurados (cliente, producto, IVA, stock, costo) y preguntas para que ChatGPT/Ralfi las haga al usuario. No emite ni escribe.",
                keywords=["contifico", "invoice", "quote", "cotizacion", "preflight", "facturar", "faltantes", "preguntas", "chatgpt", "ralfi"],
                parameters_schema=_schema(
                    {
                        "quote_ref": {"type": "string", "description": "quote_id, número visible o referencia de la cotización aprobada."},
                        "entity_id": _ENTITY_PROP,
                        "bodega_id": {"type": "string", "description": "Bodega de venta; por defecto Bodega Principal."},
                        "allow_pre_purchase": {"type": "boolean", "default": False},
                        "line_mappings": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "Mapeos opcionales por índice de línea: producto_id, porcentaje_iva, costo_unitario.",
                        },
                    },
                    ["quote_ref"],
                ),
            ),
            quote_invoice.preflight_invoice_from_quote,
        ),
        (
            _manifest(
                "contifico.invoice.from_quote.v1",
                "Invoice from approved quote",
                mode="mutation",
                risk="high",
                description="Preflight + emisión desde cotización aprobada. Si faltan datos devuelve preguntas y no emite; si está lista respeta dry_run, aprobación, idempotencia y compuerta fiscal.",
                keywords=["contifico", "invoice", "quote", "cotizacion", "facturar", "factura", "aprobada", "chatgpt", "ralfi"],
                parameters_schema=_schema(
                    {
                        "quote_ref": {"type": "string", "description": "quote_id, número visible o referencia de la cotización aprobada."},
                        "entity_id": _ENTITY_PROP,
                        "bodega_id": {"type": "string"},
                        "allow_pre_purchase": {"type": "boolean", "default": False},
                        "line_mappings": {"type": "array", "items": {"type": "object"}},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["quote_ref"],
                ),
            ),
            quote_invoice.invoice_from_quote,
        ),
        (
            _manifest(
                "contifico.journal.create.v1",
                "Create manual journal entry",
                mode="mutation",
                risk="high",
                description="Create a balanced accounting journal entry. Asiento contable manual. Preview by default; approval + idempotency required.",
                keywords=["contifico", "journal", "asiento", "asiento contable", "accounting", "contabilidad"],
                parameters_schema=_schema(
                    {
                        "fecha": {"type": "string"},
                        "glosa": {"type": "string"},
                        "detalles": {
                            "type": "array",
                            "minItems": 2,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "cuenta_id": {"type": "string"},
                                    "centro_costo_id": {"type": "string"},
                                    "tipo": {"type": "string", "enum": ["D", "H"]},
                                    "valor": {"type": "number", "exclusiveMinimum": 0},
                                },
                                "required": ["cuenta_id", "tipo", "valor"],
                            },
                        },
                        "pos_token": {"type": "string"},
                        "gasto_no_deducible": {"type": "boolean", "default": False},
                        "prefijo": {"type": "string", "default": "ASI"},
                        **_MUTATION_CONTROL_PROPS,
                    },
                    ["glosa", "detalles"],
                ),
            ),
            ops.journal_entry_create,
        ),
        (
            _manifest(
                "contifico.bank.reconcile.v1",
                "Reconcile bank rows against Contifico",
                mode="read_only",
                risk="low",
                description="Deterministic amount/date/reference matching with ambiguity reporting; no writes. Conciliación bancaria.",
                keywords=["contifico", "bank", "reconciliation", "conciliacion", "conciliación bancaria", "banco", "pagos", "depositos"],
                parameters_schema=_schema(
                    {
                        "statement_rows": {"type": "array", "items": {"type": "object"}, "description": "Filas del estado de cuenta normalizadas o salida OCR."},
                        "system_rows": {"type": "array", "items": {"type": "object"}, "description": "Movimientos/transacciones de Contifico."},
                        "date_window_days": {"type": "integer", "default": 3},
                        "min_score": {"type": "integer", "default": 45},
                    },
                    ["statement_rows", "system_rows"],
                ),
            ),
            ops.reconcile_bank_rows,
        ),
        (
            _manifest(
                "contifico.bank.statements.list.v1",
                "List Banco del Pacifico statements",
                mode="read_only",
                risk="low",
                description="List local Banco del Pacifico PDF statements available for OCR reconciliation.",
                keywords=["contifico", "banco", "pacifico", "estado", "cuenta", "pdf"],
                parameters_schema=_schema({"limit": {"type": "integer", "default": 100}}),
            ),
            statements.list_pacifico_statements,
        ),
        (
            _manifest(
                "contifico.bank.statement.parse.v1",
                "Parse Banco del Pacifico statement",
                mode="mutation",
                risk="medium",
                description="Run local OCR + candidate generation for one Pacifico PDF. Never mutates Contifico; candidates require human approval. Estado de cuenta Banco del Pacífico.",
                keywords=["contifico", "banco", "pacifico", "pacífico", "ocr", "conciliacion", "conciliación", "estado", "estado de cuenta", "cartola"],
                parameters_schema=_schema(
                    {
                        "statement_path": {"type": "string", "description": "Nombre o ruta dentro del directorio permitido de estados de cuenta."},
                        "apply": {"type": "boolean", "default": False, "description": "Solo persiste candidatos en staging; no modifica Contifico."},
                        "timeout_s": {"type": "integer", "default": 300},
                    },
                    ["statement_path"],
                ),
            ),
            statements.parse_pacifico_statement,
        ),
        (
            _manifest(
                "contifico.sri.received.scan.v1",
                "Scan SRI received invoices against Contifico",
                mode="read_only",
                risk="low",
                description="Compara XMLs de comprobantes recibidos del SRI contra facturas de proveedor (PRO/FAC) de Contífico por clave de acceso. No escribe ni duplica.",
                keywords=["contifico", "sri", "recibidos", "facturas", "duplicados", "proveedor", "xml"],
                parameters_schema=_schema(
                    {
                        "directory": {"type": "string", "description": "Subcarpeta dentro de /home/rlopez/data/sri_comprobantes; por defecto la raíz."},
                        "entity_id": _ENTITY_PROP,
                        "max_xml_files": {"type": "integer", "default": 5000},
                    }
                ),
            ),
            sri_ingest.scan_sri_received_invoices,
        ),
    ]
    context_handlers = {_customer_create_handler, _invoice_draft_handler, _invoice_create_handler}
    for manifest, handler in specs:
        if handler in context_handlers:
            register_capability(manifest, handler)
        else:
            register_capability(manifest, _wrap(handler))
