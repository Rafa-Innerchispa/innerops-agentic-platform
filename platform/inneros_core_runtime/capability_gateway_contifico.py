"""Register Contífico MCP capabilities (contifico.*.v1)."""

from __future__ import annotations

from typing import Any, Callable, Dict

from inneros_core_runtime.capability_gateway import register_capability
from inneros_core_runtime import contifico_billing as bill
from inneros_core_runtime import contifico_accounting_sync as acct
from inneros_core_runtime import contifico_operations as ops
from inneros_core_runtime import contifico_statement_bridge as statements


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
            ),
            ops.payment_create,
        ),
        (
            _manifest(
                "contifico.journal.create.v1",
                "Create manual journal entry",
                mode="mutation",
                risk="high",
                description="Create a balanced accounting journal entry. Asiento contable manual. Preview by default; approval + idempotency required.",
                keywords=["contifico", "journal", "asiento", "asiento contable", "accounting", "contabilidad"],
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
            ),
            statements.parse_pacifico_statement,
        ),
    ]
    for manifest, handler in specs:
        if handler in (
            bill.connection_status,
            bill.customer_search,
            bill.customer_get,
            bill.item_search,
            bill.invoice_get,
            bill.invoice_status,
            bill.payment_query,
            acct.accounting_entities_status,
            ops.contifico_operations_status,
            ops.warehouses_list,
            ops.bank_accounts_list,
            ops.product_stock,
            ops.reconcile_bank_rows,
            statements.list_pacifico_statements,
        ):
            register_capability(manifest, _wrap(handler))
        else:
            register_capability(manifest, handler)
