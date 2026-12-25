from unittest import mock

from inneros_core_runtime import contifico_billing as billing
from inneros_core_runtime import contifico_operations as ops
from inneros_core_runtime import contifico_quote_invoice as qi


def _quote(**overrides):
    base = {
        "quote_id": "quotedraft_test",
        "display_number": "PCD-COT-TEST-001",
        "status": "approved",
        "client_id": "persona-1",
        "title": "Trabajo aprobado",
        "total": 115.0,
        "line_items": [
            {
                "description": "Servicio técnico",
                "quantity": 1,
                "unit_price": 100.0,
                "producto_id": "prod-1",
                "porcentaje_iva": 15,
            }
        ],
    }
    base.update(overrides)
    return base


def test_preflight_quote_not_found_returns_question():
    with mock.patch("inneros_core_runtime.operational.quote_unify.resolve_canonical_quote", return_value={"ok": False}):
        out = qi.preflight_invoice_from_quote("NO-EXISTE")
    assert out["status"] == "blocked"
    assert out["missing"][0]["type"] == "quote_not_found"
    assert out["questions"]


def test_preflight_quote_not_approved_asks_for_approval():
    quote = _quote(status="draft")
    with mock.patch("inneros_core_runtime.operational.quote_unify.resolve_canonical_quote", return_value={"ok": True, "canonical_quote_id": quote["quote_id"], "quote": quote}), \
         mock.patch.object(qi, "_resolve_customer", return_value={"status": "resolved", "persona_id": "persona-1", "customer": {"razon_social": "Cliente"}}), \
         mock.patch.object(qi, "_catalog_items", return_value=[]), \
         mock.patch.object(ops, "_default_warehouse", return_value={"id": "bod-1"}), \
         mock.patch.object(ops, "_stock_shortfalls", return_value={"ok": True, "shortfalls": []}):
        out = qi.preflight_invoice_from_quote("PCD-COT-TEST-001")
    assert out["status"] == "needs_approval"
    assert any(m["type"] == "quote_not_approved" for m in out["missing"])
    assert "¿La apruebo" in out["assistant_message"]


def test_preflight_ready_builds_preview_and_next_action():
    quote = _quote()
    with mock.patch("inneros_core_runtime.operational.quote_unify.resolve_canonical_quote", return_value={"ok": True, "canonical_quote_id": quote["quote_id"], "quote": quote}), \
         mock.patch.object(qi, "_resolve_customer", return_value={"status": "resolved", "persona_id": "persona-1", "customer": {"razon_social": "Cliente Demo"}}), \
         mock.patch.object(qi, "_catalog_items", return_value=[]), \
         mock.patch.object(ops, "_default_warehouse", return_value={"id": "bod-1"}), \
         mock.patch.object(ops, "_stock_shortfalls", return_value={"ok": True, "shortfalls": []}):
        out = qi.preflight_invoice_from_quote("PCD-COT-TEST-001")
    assert out["status"] == "ready"
    assert out["resolved"]["persona_id"] == "persona-1"
    assert out["resolved"]["totals"]["total"] == 115.0
    assert out["next_action"]["capability_id"] == "contifico.invoice.pre_purchase.v1"
    assert out["next_action"]["parameters"]["dry_run"] is True
    assert "lista para facturar" in out["assistant_message"]


def test_preflight_generic_quote_line_asks_which_product():
    quote = _quote(line_items=[{"description": "Item", "quantity": 2, "unit_price": 50, "total": 0}])
    with mock.patch("inneros_core_runtime.operational.quote_unify.resolve_canonical_quote", return_value={"ok": True, "canonical_quote_id": quote["quote_id"], "quote": quote}), \
         mock.patch.object(qi, "_resolve_customer", return_value={"status": "resolved", "persona_id": "persona-1", "customer": {"razon_social": "Cliente Demo"}}), \
         mock.patch.object(qi, "_catalog_items", return_value=[{"id": "prod-1", "nombre": "Router", "porcentaje_iva": 15}]), \
         mock.patch.object(ops, "_default_warehouse", return_value={"id": "bod-1"}):
        out = qi.preflight_invoice_from_quote("PCD-COT-TEST-001")
    assert out["status"] == "needs_input"
    assert any(m["type"] == "product_mapping_required" for m in out["missing"])
    assert "línea 1" in out["assistant_message"]


def test_preflight_stock_shortfall_asks_decision_and_cost():
    quote = _quote()
    shortfall = {
        "producto_id": "prod-1",
        "cantidad_requerida": 1.0,
        "cantidad_disponible": 0.0,
        "cantidad_faltante": 1.0,
        "costo_unitario": None,
    }
    with mock.patch("inneros_core_runtime.operational.quote_unify.resolve_canonical_quote", return_value={"ok": True, "canonical_quote_id": quote["quote_id"], "quote": quote}), \
         mock.patch.object(qi, "_resolve_customer", return_value={"status": "resolved", "persona_id": "persona-1", "customer": {"razon_social": "Cliente Demo"}}), \
         mock.patch.object(qi, "_catalog_items", return_value=[]), \
         mock.patch.object(ops, "_default_warehouse", return_value={"id": "bod-1"}), \
         mock.patch.object(ops, "_stock_shortfalls", return_value={"ok": True, "shortfalls": [shortfall]}):
        out = qi.preflight_invoice_from_quote("PCD-COT-TEST-001")
    assert out["status"] == "needs_input"
    assert any(m["type"] == "stock_shortfall" for m in out["missing"])
    assert any(m["type"] == "pre_purchase_cost_required" for m in out["missing"])
    assert "costo unitario" in out["assistant_message"].lower()


def test_invoice_from_quote_executes_only_when_ready_and_not_dry_run():
    preflight_ready = {
        "ok": True,
        "status": "ready",
        "quote": {"display_number": "PCD-COT-TEST-001"},
        "resolved": {
            "persona_id": "persona-1",
            "lines": [{"producto_id": "prod-1", "cantidad": 1, "precio": 100, "porcentaje_iva": 15}],
            "bodega_id": "bod-1",
            "shortfalls": [],
        },
    }
    with mock.patch.object(qi, "preflight_invoice_from_quote", return_value=preflight_ready), \
         mock.patch.object(ops, "invoice_with_pre_purchase", return_value={"ok": True, "dry_run": False, "invoice": {"document_id": "doc-1"}}) as execute:
        preview = qi.invoice_from_quote("PCD-COT-TEST-001", dry_run=True)
        executed = qi.invoice_from_quote(
            "PCD-COT-TEST-001",
            dry_run=False,
            owner_approved=True,
            approved_by="RAFAEL",
            idempotency_key="idem-quote-1",
        )
    assert preview["executed"] is False
    assert executed["executed"] is True
    assert execute.call_count == 2
    assert execute.call_args.kwargs["dry_run"] is False
    assert execute.call_args.kwargs["owner_approved"] is True


def test_invoice_from_quote_returns_questions_without_executing():
    preflight_missing = {
        "ok": True,
        "status": "needs_input",
        "quote": {"display_number": "PCD-COT-TEST-001"},
        "missing": [{"type": "product_mapping_required"}],
        "questions": ["¿Qué producto corresponde?"],
    }
    with mock.patch.object(qi, "preflight_invoice_from_quote", return_value=preflight_missing), \
         mock.patch.object(ops, "invoice_with_pre_purchase") as execute:
        out = qi.invoice_from_quote("PCD-COT-TEST-001", dry_run=False)
    assert out["executed"] is False
    assert out["status"] == "needs_input"
    execute.assert_not_called()
