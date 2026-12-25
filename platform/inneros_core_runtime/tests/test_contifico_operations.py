import tempfile
from pathlib import Path
from unittest import mock

from inneros_core_runtime import contifico_billing as billing
from inneros_core_runtime import contifico_operations as ops
from inneros_core_runtime import contifico_statement_bridge as statements


def test_inventory_entry_preview_requires_price_and_builds_v2_payload():
    with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"):
        preview = ops.inventory_movement_create(
            tipo="ING",
            fecha="2026-12-24",
            bodega_id="bod-1",
            descripcion="Compra pendiente",
            detalles=[{"producto_id": "prod-1", "cantidad": 2, "precio": 10.5}],
            entity_id="pcdoctor",
        )
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert preview["payload"]["tipo"] == "ING"
    assert preview["payload"]["fecha"] == "24/12/2026"
    assert preview["payload"]["detalles"][0]["producto_id"] == "prod-1"
    assert preview["payload"]["detalles"][0]["precio"] == "10.5"

    bad = ops.inventory_movement_create(
        tipo="ING",
        fecha="24/12/2026",
        bodega_id="bod-1",
        descripcion="Sin costo",
        detalles=[{"producto_id": "prod-1", "cantidad": 2}],
    )
    assert bad["ok"] is False
    assert bad["error"] == "inventory_entry_price_required"


def test_inventory_transfer_requires_destination_and_pos():
    no_dest = ops.inventory_movement_create(
        tipo="TRA", fecha="24/12/2026", bodega_id="bod-1", descripcion="Traslado",
        detalles=[{"producto_id": "p1", "cantidad": 1}],
    )
    assert no_dest["error"] == "bodega_destino_id_required_for_transfer"
    with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"):
        preview = ops.inventory_movement_create(
            tipo="TRA", fecha="24/12/2026", bodega_id="bod-1", descripcion="Traslado",
            bodega_destino_id="bod-2", detalles=[{"producto_id": "p1", "cantidad": 1}],
        )
    assert preview["ok"] is True
    assert preview["payload"]["bodega_destino_id"] == "bod-2"
    assert preview["payload"]["pos"] == "pos-uuid"


def test_inventory_write_requires_approval_and_idempotency():
    with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"):
        denied = ops.inventory_movement_create(
            tipo="EGR", fecha="24/12/2026", bodega_id="bod-1", descripcion="Salida",
            detalles=[{"producto_id": "p1", "cantidad": 1}], dry_run=False,
        )
        no_key = ops.inventory_movement_create(
            tipo="EGR", fecha="24/12/2026", bodega_id="bod-1", descripcion="Salida",
            detalles=[{"producto_id": "p1", "cantidad": 1}], dry_run=False,
            owner_approved=True, approved_by="RAFAEL",
        )
    assert denied["error"] == "owner_approval_required"
    assert no_key["error"] == "idempotency_key_required"


def test_inventory_write_posts_to_v2_and_is_idempotent():
    with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"), \
         mock.patch.object(billing, "_idempotency_get", return_value=None), \
         mock.patch.object(billing, "_idempotency_put") as put, \
         mock.patch.object(billing, "_audit"), \
         mock.patch.object(ops, "_v2_request", return_value={"ok": True, "status": 201, "data": {"id": "mov-1", "codigo": "ING 1", "estado": "G"}}) as request:
        result = ops.inventory_movement_create(
            tipo="ING", fecha="24/12/2026", bodega_id="bod-1", descripcion="Ingreso",
            detalles=[{"producto_id": "p1", "cantidad": 1, "precio": 5}],
            dry_run=False, owner_approved=True, approved_by="RAFAEL", idempotency_key="idem-1",
        )
    assert result["ok"] is True
    assert result["movement_id"] == "mov-1"
    request.assert_called_once()
    assert request.call_args.args[:2] == ("POST", "/movimiento-inventario/")
    put.assert_called_once()


def test_product_stock_normalizes_warehouse_breakdown():
    with mock.patch.object(ops, "_v2_request", return_value={"ok": True, "data": [{"bodega_id": "b1", "bodega_nombre": "Principal", "cantidad": "3.5"}]}):
        out = ops.product_stock("p1", entity_id="pcdoctor")
    assert out["ok"] is True
    assert out["total"] == 3.5
    assert out["stocks"][0]["bodega_id"] == "b1"


def test_pre_purchase_requires_explicit_cost():
    with mock.patch.object(ops, "_default_warehouse", return_value={"id": "bod-1"}), \
         mock.patch.object(ops, "product_stock", return_value={"ok": True, "stocks": [{"bodega_id": "bod-1", "cantidad": 0}]}):
        missing = ops.invoice_with_pre_purchase(
            persona_id="cli-1",
            lines=[{"producto_id": "p1", "cantidad": 2, "precio": 20, "porcentaje_iva": 15}],
            allow_pre_purchase=True,
        )
        preview = ops.invoice_with_pre_purchase(
            persona_id="cli-1",
            lines=[{"producto_id": "p1", "cantidad": 2, "precio": 20, "porcentaje_iva": 15, "costo_unitario": 10}],
            allow_pre_purchase=True,
        )
    assert missing["ok"] is False
    assert missing["error"] == "pre_purchase_cost_required"
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert preview["shortfalls"][0]["cantidad_faltante"] == 2.0
    assert preview["stock_provision"]["provision_needed"] is True


def test_purchase_document_preview_uses_supplier_registry():
    with mock.patch.object(ops, "_party_block", return_value={"ruc": "0999999999001", "razon_social": "Proveedor"}), \
         mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"):
        out = ops.purchase_document_create(
            persona_id="prov-1",
            lines=[{"producto_id": "p1", "cantidad": 2, "precio": 10, "porcentaje_iva": 15}],
            documento="001-001-000001234",
            descripcion="Compra equipos",
        )
    assert out["ok"] is True
    assert out["payload"]["tipo_registro"] == "PRO"
    assert out["payload"]["tipo_documento"] == "FAC"
    assert out["payload"]["persona"]["ruc"] == "0999999999001"
    assert out["totals"]["iva"] == 3.0
    assert out["totals"]["total"] == 23.0


def test_payment_validation_and_preview():
    bad = ops.payment_create(document_id="doc-1", forma_cobro="TC", monto=10)
    assert bad["error"] == "tipo_ping_required_for_card"
    preview = ops.payment_create(
        document_id="doc-1", forma_cobro="TRA", monto=10.5, fecha="2026-12-24",
        cuenta_bancaria_id="bank-1", numero_comprobante="TR-1",
    )
    assert preview["ok"] is True
    assert preview["payload"]["forma_cobro"] == "TRA"
    assert preview["payload"]["fecha"] == "24/12/2026"
    assert preview["payload"]["cuenta_bancaria_id"] == "bank-1"


def test_journal_entry_must_balance_and_preview_shape():
    unbalanced = ops.journal_entry_create(
        fecha="24/12/2026", glosa="Ajuste",
        detalles=[{"cuenta_id": "a", "tipo": "D", "valor": 10}, {"cuenta_id": "b", "tipo": "H", "valor": 9}],
    )
    assert unbalanced["error"] == "journal_not_balanced"
    with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"):
        out = ops.journal_entry_create(
            fecha="24/12/2026", glosa="Provisión compra",
            detalles=[{"cuenta_id": "inv", "tipo": "D", "valor": 100}, {"cuenta_id": "prov", "tipo": "H", "valor": 100}],
        )
    assert out["ok"] is True
    assert out["payload"]["fecha"] == "24/12/2026"
    assert out["payload"]["detalles"][0]["tipo"] == "D"
    assert out["totals"] == {"debit": 100.0, "credit": 100.0}


def test_bank_reconciliation_matches_unique_amount_date_and_direction():
    statement = [
        {"fecha": "2026-12-01", "monto": 100.0, "tipo": "C", "referencia": "TRANSFERENCIA 123", "descripcion": "Depósito cliente"},
        {"fecha": "2026-12-02", "monto": 50.0, "tipo": "D", "referencia": "PAGO PROVEEDOR", "descripcion": "Salida"},
    ]
    system = [
        {"fecha": "01/12/2026", "monto": 100.0, "tipo": "E", "numero_comprobante": "123", "descripcion": "Depósito cliente"},
        {"fecha": "06/12/2026", "monto": 50.0, "tipo": "S", "numero_comprobante": "999", "descripcion": "Salida"},
    ]
    out = ops.reconcile_bank_rows(statement_rows=statement, system_rows=system)
    assert out["matched_count"] == 1
    assert out["unmatched_statement_count"] == 1
    assert out["matches"][0]["statement"]["amount"] == 100.0
    assert out["matches"][0]["confidence"] == "high"


def test_bank_reconciliation_reports_ambiguous_candidates():
    statement = [{"fecha": "2026-12-01", "monto": 25.0, "tipo": "C", "referencia": "DEPOSITO"}]
    system = [
        {"fecha": "01/12/2026", "monto": 25.0, "tipo": "E", "numero_comprobante": "A"},
        {"fecha": "01/12/2026", "monto": 25.0, "tipo": "E", "numero_comprobante": "B"},
    ]
    out = ops.reconcile_bank_rows(statement_rows=statement, system_rows=system)
    assert out["matched_count"] == 0
    assert out["unmatched_statement_count"] == 1
    assert len(out["unmatched_statement"][0]["candidates"]) == 2


def test_bank_reconciliation_accepts_quoteops_transaction_shape():
    out = ops.reconcile_bank_rows(
        statement_rows=[
            {
                "transaction_date": "2026-01-18",
                "direction": "credit",
                "amount": 250.0,
                "reference": "TRANSFERENCIA",
                "description": "TORRES BELLINI",
            }
        ],
        system_rows=[{"fecha_emision": "18/01/2026", "monto": 250.0, "tipo": "E", "numero_comprobante": "TR-1"}],
    )
    assert out["matched_count"] == 1


def test_statement_bridge_rejects_path_traversal_and_lists_pdfs():
    with tempfile.TemporaryDirectory(prefix="inneros-statement-test-") as raw:
        tmp_path = Path(raw)
        pdf = tmp_path / "PacificoEnero2026.pdf"
        pdf.write_bytes(b"%PDF-1.4 test")
        other = tmp_path / "otro.txt"
        other.write_text("no", encoding="utf-8")
        with mock.patch.object(statements, "STATEMENTS_DIR", tmp_path):
            listed = statements.list_pacifico_statements()
            with mock.patch.object(statements, "QUOTEOPS_PYTHON", tmp_path / "missing-python"), \
                 mock.patch.object(statements, "RUNNER", tmp_path / "missing-runner.py"):
                parsed = statements.parse_pacifico_statement(str(pdf))
            outside = statements.parse_pacifico_statement(str(other))
    assert listed["ok"] is True
    assert listed["count"] == 1
    assert listed["statements"][0]["file"] == "PacificoEnero2026.pdf"
    # The runner path is missing in the test environment; path validation must
    # pass before it reports the runtime as unavailable.
    assert parsed["error"] == "quoteops_ocr_runtime_missing"
    assert outside["error"] == "statement_must_be_pdf"


def test_customer_create_uses_v2_pos_param():
    with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-uuid"), \
         mock.patch.object(billing, "customer_search", return_value={"ok": True, "count": 0}), \
         mock.patch.object(billing, "_request", return_value={"ok": True, "status": 201, "data": {"id": "person-1"}}) as request, \
         mock.patch.object(billing, "_audit"):
        out = billing.customer_create(
            {"razon_social": "Cliente Demo", "ruc": "0999999999001", "email": "demo@example.com"},
            entity_id="pcdoctor",
        )
    assert out["ok"] is True
    assert out["persona_id"] == "person-1"
    kwargs = request.call_args.kwargs
    assert kwargs["api_base"] == billing.CONTIFICO_API_V2_BASE
    assert kwargs["params"] == {"pos": "pos-uuid"}


def test_ensure_stock_dry_run_includes_accrual_journal_preview():
    with mock.patch.object(ops, "_default_warehouse", return_value={"id": "bod-1"}), \
         mock.patch.object(ops, "product_stock", return_value={"ok": True, "stocks": [{"bodega_id": "bod-1", "cantidad": 0}]}), \
         mock.patch.object(ops, "_account_lookup", side_effect=[{"ok": True, "account_id": "transit"}, {"ok": True, "account_id": "ap"}]), \
         mock.patch.object(ops, "inventory_movement_create", return_value={"ok": True, "dry_run": True, "movement_id": "mov-1"}) as movement, \
         mock.patch.object(ops, "journal_entry_create", return_value={"ok": True, "dry_run": True, "totals": {"debit": 20.0, "credit": 20.0}}) as journal:
        out = ops.ensure_stock_for_lines(
            lines=[{"producto_id": "p1", "cantidad": 2, "precio": 50, "porcentaje_iva": 15, "costo_unitario": 10}],
            entity_id="pcdoctor",
        )
    assert out["ok"] is True
    assert out["expected_total"] == 20.0
    assert out["accrual"]["ok"] is True
    movement.assert_called_once()
    journal.assert_called_once()
    details = journal.call_args.kwargs["detalles"]
    assert details == [
        {"cuenta_id": "transit", "tipo": "D", "valor": 20.0},
        {"cuenta_id": "ap", "tipo": "H", "valor": 20.0},
    ]


def test_supplier_payment_preview_uses_ap_and_bank_accounts():
    with mock.patch.object(ops, "bank_accounts_list", return_value={"ok": True, "bank_accounts": [{"id": "bank-1", "nombre": "Banco del Pacifico", "cuenta_contable": "Banco del Pacífico Cta. Cte. 04996984"}]}), \
         mock.patch.object(ops, "_account_lookup", side_effect=[{"ok": True, "account_id": "bank-acct"}, {"ok": True, "account_id": "ap-acct"}]), \
         mock.patch.object(ops, "journal_entry_create", return_value={"ok": True, "dry_run": True, "totals": {"debit": 100.0, "credit": 100.0}}) as journal:
        out = ops.supplier_payment_create(
            monto=100,
            cuenta_bancaria_id="bank-1",
            glosa="Pago factura proveedor 123",
            entity_id="pcdoctor",
        )
    assert out["ok"] is True
    assert out["bank_accounting_account"]["account_id"] == "bank-acct"
    assert out["accounts_payable_account"]["account_id"] == "ap-acct"
    details = journal.call_args.kwargs["detalles"]
    assert details == [
        {"cuenta_id": "ap-acct", "tipo": "D", "valor": 100.0},
        {"cuenta_id": "bank-acct", "tipo": "H", "valor": 100.0},
    ]
