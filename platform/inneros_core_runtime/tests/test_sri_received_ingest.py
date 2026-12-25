import tempfile
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

from inneros_core_runtime import contifico_billing as billing
from inneros_core_runtime import sri_received_ingest as ingest


def _invoice_xml(access_key: str, invoice_number: str = "001-001-000000001", total: str = "11.50") -> str:
    estab, pto, sec = invoice_number.split("-")
    comp = f"""<factura id="comprobante" version="2.1.0"><infoTributaria><ambiente>2</ambiente><tipoEmision>1</tipoEmision><razonSocial>PROVEEDOR DEMO</razonSocial><ruc>1791256115001</ruc><claveAcceso>{access_key}</claveAcceso><codDoc>01</codDoc><estab>{estab}</estab><ptoEmi>{pto}</ptoEmi><secuencial>{sec}</secuencial></infoTributaria><infoFactura><fechaEmision>02/11/2026</fechaEmision><totalSinImpuestos>10.00</totalSinImpuestos><totalConImpuestos><totalImpuesto><codigo>2</codigo><valor>1.50</valor></totalImpuesto></totalConImpuestos><importeTotal>{total}</importeTotal></infoFactura></factura>"""
    return f"<autorizacion><estado>AUTORIZADO</estado><numeroAutorizacion>{access_key}</numeroAutorizacion><comprobante>{escape(comp)}</comprobante></autorizacion>"


def test_sri_received_scan_detects_already_entered_and_missing_by_access_key():
    key_existing = "0" * 49
    key_missing = "1" * 49
    with tempfile.TemporaryDirectory(prefix="sri-scan-test-") as raw:
        root = Path(raw)
        (root / f"{key_existing}.xml").write_text(_invoice_xml(key_existing), encoding="utf-8")
        (root / f"{key_missing}.xml").write_text(_invoice_xml(key_missing), encoding="utf-8")
        with mock.patch.object(ingest, "BASE_DIR", root), \
             mock.patch.object(billing, "_request", return_value={"ok": True, "data": {"results": [{"autorizacion": key_existing, "documento": "001-001-000000001"}], "next": None}}) as request:
            out = ingest.scan_sri_received_invoices()
    assert out["ok"] is True
    assert out["parsed"] == 2
    assert out["already_in_contifico"] == 1
    assert out["missing_in_contifico"] == 1
    assert out["missing_documents"][0]["access_key"] == key_missing
    assert out["mutates_contifico"] is False
    assert request.call_args.kwargs["params"]["tipo_registro"] == "PRO"
    assert request.call_args.kwargs["params"]["tipo"] == "FAC"
