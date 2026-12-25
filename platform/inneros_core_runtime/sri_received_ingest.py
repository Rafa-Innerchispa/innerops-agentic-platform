"""Read-only preflight for SRI received invoices before Contifico ingestion.

Downloads from the SRI portal are read-only.  Before any supplier document is
created in Contifico, this module parses the XML access keys and compares them
with existing ``tipo_registro=PRO`` / ``tipo=FAC`` documents in Contifico.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from inneros_core_runtime import contifico_billing as billing
from inneros_core_runtime import contifico_operations as ops

BASE_DIR = Path(os.getenv("INNEROS_SRI_COMPROBANTES_DIR", "/home/rlopez/data/sri_comprobantes"))
V2_BASE = ops.V2_BASE


def _resolve_dir(directory: str | None) -> Path:
    base = BASE_DIR.resolve()
    raw = Path(str(directory or "").strip()) if directory else base
    candidate = raw if raw.is_absolute() else base / raw
    resolved = candidate.resolve()
    if resolved != base and base not in resolved.parents:
        raise ValueError("sri_directory_outside_allowed_root")
    if not resolved.is_dir():
        raise ValueError("sri_directory_not_found")
    return resolved


def _parse_invoice_xml(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()
    access_key = str(root.findtext("numeroAutorizacion") or "").strip()
    comprobante_text = root.findtext("comprobante") or ""
    if not comprobante_text:
        raise ValueError("sri_xml_missing_comprobante")
    comp = ET.fromstring(comprobante_text)
    ruc = str(comp.findtext(".//infoTributaria/ruc") or "").strip()
    razon = str(comp.findtext(".//infoTributaria/razonSocial") or "").strip()
    estab = str(comp.findtext(".//infoTributaria/estab") or "").strip()
    pto = str(comp.findtext(".//infoTributaria/ptoEmi") or "").strip()
    sec = str(comp.findtext(".//infoTributaria/secuencial") or "").strip()
    fecha = str(comp.findtext(".//infoFactura/fechaEmision") or "").strip()
    total = str(comp.findtext(".//infoFactura/importeTotal") or "").strip()
    subtotal = str(comp.findtext(".//infoFactura/totalSinImpuestos") or "").strip()
    iva = ""
    for total_tax in comp.findall(".//infoFactura/totalConImpuestos/totalImpuesto"):
        if str(total_tax.findtext("codigo") or "") == "2":
            iva = str(total_tax.findtext("valor") or "").strip()
            break
    return {
        "file": path.name,
        "path": str(path),
        "access_key": access_key,
        "supplier_ruc": ruc,
        "supplier_name": razon,
        "invoice_number": f"{estab}-{pto}-{sec}",
        "fecha_emision": fecha,
        "subtotal": subtotal,
        "iva": iva,
        "total": total,
    }


def _date_key(value: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(value or "").strip())
    if not match:
        return None
    day, month, year = map(int, match.groups())
    return year, month, day


def _fetch_contifico_supplier_invoices(*, entity_id: str, date_from: str, date_to: str) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    page = 1
    while page <= 100:
        out = billing._request(
            "GET",
            "/documento/",
            params={
                "tipo_registro": "PRO",
                "tipo": "FAC",
                "fecha_inicial": date_from,
                "fecha_final": date_to,
                "result_size": 100,
                "page": page,
            },
            api_base=V2_BASE,
            entity_id=entity_id,
        )
        if not out.get("ok"):
            return {"ok": False, "error": "contifico_documents_query_failed", "status": out.get("status")}
        data = out.get("data") if isinstance(out.get("data"), dict) else {}
        batch = data.get("results") or []
        rows.extend(row for row in batch if isinstance(row, dict))
        if not batch or not data.get("next"):
            break
        page += 1
    return {"ok": True, "rows": rows}


def scan_sri_received_invoices(
    directory: str | None = None,
    *,
    entity_id: str | None = "pcdoctor",
    max_xml_files: int = 5000,
) -> dict[str, Any]:
    """Compare local SRI XMLs with Contifico supplier FACs by access key."""
    try:
        root = _resolve_dir(directory)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    files = sorted(root.rglob("*.xml"))[: max(1, min(int(max_xml_files or 5000), 20000))]
    parsed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for path in files:
        try:
            row = _parse_invoice_xml(path)
            if not row["access_key"]:
                errors.append({"file": path.name, "error": "missing_access_key"})
                continue
            parsed.append(row)
        except Exception as exc:  # noqa: BLE001
            errors.append({"file": path.name, "error": type(exc).__name__})
    if not parsed:
        return {"ok": True, "directory": str(root), "xml_files": len(files), "parsed": 0, "errors": errors, "already_in_contifico": 0, "missing_in_contifico": 0}
    dates = [d for d in (_date_key(row["fecha_emision"]) for row in parsed) if d]
    if not dates:
        return {"ok": False, "error": "sri_invoice_dates_missing", "directory": str(root), "parsed": len(parsed), "errors": errors}
    min_d, max_d = min(dates), max(dates)
    date_from = f"{min_d[0]:04d}-{min_d[1]:02d}-{min_d[2]:02d}".replace("-", "/")
    # Convert YYYY/MM/DD to DD/MM/YYYY for Contifico.
    date_from = f"{min_d[2]:02d}/{min_d[1]:02d}/{min_d[0]:04d}"
    date_to = f"{max_d[2]:02d}/{max_d[1]:02d}/{max_d[0]:04d}"
    fetched = _fetch_contifico_supplier_invoices(entity_id=str(entity_id or "pcdoctor"), date_from=date_from, date_to=date_to)
    if not fetched.get("ok"):
        return {**fetched, "directory": str(root), "parsed": len(parsed)}
    existing_keys = {str(row.get("autorizacion") or "").strip() for row in fetched["rows"] if row.get("autorizacion")}
    for row in parsed:
        row["already_in_contifico"] = row["access_key"] in existing_keys
    seen: dict[str, int] = {}
    for row in parsed:
        seen[row["access_key"]] = seen.get(row["access_key"], 0) + 1
    duplicates = [{"access_key": key, "count": count} for key, count in seen.items() if count > 1]
    already = [row for row in parsed if row["already_in_contifico"]]
    missing = [row for row in parsed if not row["already_in_contifico"]]
    return {
        "ok": True,
        "directory": str(root),
        "entity_id": str(entity_id or "pcdoctor"),
        "xml_files": len(files),
        "parsed": len(parsed),
        "unique_access_keys": len(seen),
        "duplicate_xml_keys": duplicates,
        "date_from": date_from,
        "date_to": date_to,
        "contifico_supplier_facs_in_range": len(fetched["rows"]),
        "contifico_unique_access_keys": len(existing_keys),
        "already_in_contifico": len(already),
        "missing_in_contifico": len(missing),
        "missing_documents": missing,
        "already_documents": [{"file": row["file"], "access_key": row["access_key"], "invoice_number": row["invoice_number"], "supplier_ruc": row["supplier_ruc"], "total": row["total"]} for row in already[:100]],
        "parse_errors": errors,
        "mutates_contifico": False,
    }
