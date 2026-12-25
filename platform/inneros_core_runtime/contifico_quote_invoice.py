"""Quote-to-invoice preflight and execution for conversational agents.

This is the orchestration layer that turns a user utterance such as
"factura lo de Baires que está aprobado" into a deterministic, structured
preflight.  The conversational agent (ChatGPT / Ralfi IA through MCP) is the
one that asks the user the generated questions; the ERP never guesses missing
customer, product, tax-rate or stock-cost data.
"""

from __future__ import annotations

import re
from typing import Any

from inneros_core_runtime import contifico_billing as billing
from inneros_core_runtime import contifico_operations as ops
from raphiia_openai import mongo_store

APPROVED_QUOTE_STATUSES = frozenset({"approved", "sent", "accepted"})
GENERIC_TOKENS = {
    "de", "del", "la", "el", "los", "las", "y", "o", "para", "con", "por", "en",
    "un", "una", "unos", "unas", "al", "a", "item", "items", "servicio", "service",
    "producto", "product", "cotizacion", "cotización", "instalacion", "instalación",
    "configuracion", "configuración", "mantenimiento", "equipo", "equipos",
}


def _norm(value: Any) -> str:
    text = "".join(ch.lower() if ch.isalnum() else " " for ch in str(value or ""))
    return re.sub(r"\s+", " ", text).strip()


def _tokens(value: Any) -> set[str]:
    return {tok for tok in _norm(value).split() if len(tok) >= 3 and tok not in GENERIC_TOKENS}


def _catalog_items() -> list[dict[str, Any]]:
    try:
        doc = mongo_store.get_db()["contifico_catalog"].find_one({"kind": "productos"}) or {}
        return [row for row in (doc.get("items") or []) if isinstance(row, dict)]
    except Exception:
        return []


def _find_quotes_by_text(text: str) -> list[dict[str, Any]]:
    raw = str(text or "").strip()
    if not raw:
        return []
    try:
        db = mongo_store.get_db()
        pattern = {"$regex": re.escape(raw), "$options": "i"}
        rows = list(
            db["ops_quote_drafts"]
            .find({"$or": [{"title": pattern}, {"client_name": pattern}, {"display_number": pattern}]})
            .sort("updated_at", -1)
            .limit(5)
        )
        return [dict(row) for row in rows]
    except Exception:
        return []


def _public_quote_option(quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "quote_id": quote.get("quote_id"),
        "display_number": quote.get("display_number"),
        "status": quote.get("status"),
        "title": quote.get("title"),
        "client_name": quote.get("client_name"),
        "total": quote.get("total"),
    }


def _tax_rate_from(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    if not rate.is_integer() or rate < 0 or rate > 100:
        return None
    return int(rate)


def _match_catalog_line(line: dict[str, Any], catalog: list[dict[str, Any]]) -> dict[str, Any]:
    explicit_pid = str(line.get("producto_id") or line.get("product_id") or "").strip()
    if explicit_pid and not explicit_pid.startswith(("invitem_", "item_")):
        for row in catalog:
            if str(row.get("id") or row.get("contifico_product_id") or "") == explicit_pid:
                return {"status": "matched", "product": row, "reason": "producto_id_explicit"}
        return {
            "status": "matched",
            "product": {"id": explicit_pid, "nombre": line.get("description") or line.get("descripcion")},
            "reason": "producto_id_explicit",
        }

    sku = str(line.get("sku") or line.get("codigo") or "").strip().lower()
    if sku:
        exact = [
            row for row in catalog
            if sku in {
                str(row.get("codigo") or "").lower(),
                str(row.get("ralfia_sku") or "").lower(),
                str(row.get("legacy_codigo") or "").lower(),
            }
        ]
        if len(exact) == 1:
            return {"status": "matched", "product": exact[0], "reason": "sku_exact"}
        if len(exact) > 1:
            return {"status": "ambiguous", "candidates": exact[:5], "reason": "sku_multiple"}

    description = str(line.get("description") or line.get("descripcion") or line.get("name") or "").strip()
    query_tokens = _tokens(description)
    scored: list[tuple[int, dict[str, Any]]] = []
    if query_tokens:
        for row in catalog:
            hay = _norm(f"{row.get('nombre') or ''} {row.get('descripcion') or ''} {row.get('codigo') or ''} {row.get('ralfia_sku') or ''}")
            hits = sum(1 for tok in query_tokens if tok in hay)
            if hits:
                scored.append((hits, row))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if scored:
        best_score = scored[0][0]
        best_rows = [row for score, row in scored if score == best_score]
        threshold = 1 if len(query_tokens) == 1 else max(2, (len(query_tokens) + 1) // 2)
        if best_score >= threshold and len(best_rows) == 1:
            return {"status": "matched", "product": best_rows[0], "reason": f"description_tokens_{best_score}"}
        return {"status": "ambiguous", "candidates": [row for _, row in scored[:5]], "reason": "description_multiple_or_low_confidence"}
    return {"status": "missing", "candidates": [], "reason": "no_catalog_match"}


def _resolve_customer(quote: dict[str, Any], *, entity_id: str | None) -> dict[str, Any]:
    client_id = str(quote.get("client_id") or "").strip()
    client_name = str(quote.get("client_name") or "").strip()
    client_email = str(quote.get("client_email") or "").strip()

    if client_id:
        direct = billing.customer_get(client_id, entity_id=entity_id)
        if direct.get("ok"):
            return {"status": "resolved", "persona_id": client_id, "customer": direct.get("customer"), "source": "client_id_contifico"}

    identifier = client_id or client_name or client_email
    local_candidates: list[dict[str, Any]] = []
    if identifier:
        try:
            from inneros_core_runtime import pcdoctor_store

            resolved = pcdoctor_store.resolve_client(identifier, limit=5)
            local_candidates = list(resolved.get("matches") or [])
        except Exception:
            local_candidates = []

    # Fast path: the Contifico mirror already has persona_id. Verify it with
    # customer_get instead of scanning dozens of live API pages.
    local_mirror_matches: list[dict[str, Any]] = []
    try:
        db = mongo_store.get_db()
        for local in local_candidates:
            tax_id = str(local.get("tax_id") or "").strip()
            email = str(local.get("email") or "").strip()
            clauses: list[dict[str, Any]] = []
            if tax_id:
                clauses.extend([{"ruc": tax_id}, {"cedula": tax_id}])
            if email:
                clauses.append({"email": email})
            if not clauses:
                continue
            for row in db["contifico_personas"].find({"$or": clauses}).limit(5):
                pid = str(row.get("persona_id") or "").strip()
                if pid and pid not in {str(x.get("persona_id") or "") for x in local_mirror_matches}:
                    local_mirror_matches.append({"persona_id": pid, "razon_social": row.get("nombre"), "ruc": row.get("ruc"), "cedula": row.get("cedula"), "email": row.get("email")})
    except Exception:
        local_mirror_matches = []
    if len(local_mirror_matches) == 1:
        pid = local_mirror_matches[0]["persona_id"]
        verified = billing.customer_get(pid, entity_id=entity_id)
        if verified.get("ok"):
            return {"status": "resolved", "persona_id": pid, "customer": verified.get("customer"), "source": "contifico_personas_mirror"}

    contifico_matches: list[dict[str, Any]] = []
    for local in local_candidates:
        tax_id = str(local.get("tax_id") or "").strip()
        email = str(local.get("email") or client_email or "").strip()
        name = str(local.get("legal_name") or local.get("display_name") or client_name or "").strip()
        search = billing.customer_search(
            query=tax_id or name or email,
            cedula=tax_id if len(tax_id) == 10 else None,
            ruc=tax_id if len(tax_id) == 13 else None,
            email=email or None,
            entity_id=entity_id,
            max_pages=40,
        )
        if search.get("ok"):
            contifico_matches.extend(search.get("customers") or [])

    unique: dict[str, dict[str, Any]] = {}
    for row in contifico_matches:
        pid = str(row.get("persona_id") or "").strip()
        if pid:
            unique[pid] = row
    matches = list(unique.values())
    if len(matches) == 1:
        return {"status": "resolved", "persona_id": matches[0]["persona_id"], "customer": matches[0], "source": "customer_search"}

    if len(matches) > 1:
        return {
            "status": "ambiguous",
            "candidates": matches[:5],
            "missing": {
                "field": "persona_id",
                "type": "customer_disambiguation",
                "message": "Hay más de un cliente posible en Contifico; elige uno.",
                "options": [
                    {"persona_id": row.get("persona_id"), "razon_social": row.get("razon_social"), "ruc": row.get("ruc"), "cedula": row.get("cedula"), "email": row.get("email")}
                    for row in matches[:5]
                ],
            },
        }

    local_hint = local_candidates[0] if local_candidates else {}
    hint = {
        "razon_social": local_hint.get("legal_name") or local_hint.get("display_name") or client_name,
        "ruc": local_hint.get("tax_id") if len(str(local_hint.get("tax_id") or "")) == 13 else None,
        "cedula": local_hint.get("tax_id") if len(str(local_hint.get("tax_id") or "")) == 10 else None,
        "email": local_hint.get("email") or client_email,
        "direccion": local_hint.get("address"),
        "telefonos": local_hint.get("phone"),
    }
    return {
        "status": "missing",
        "local_customer": local_hint,
        "missing": {
            "field": "persona_id",
            "type": "customer_not_found_in_contifico",
            "message": "No encontré el cliente en Contifico. Confirma o completa sus datos para crearlo.",
            "suggested_payload": {k: v for k, v in hint.items() if v},
        },
    }


def _candidate_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "producto_id": row.get("id") or row.get("contifico_product_id"),
        "nombre": row.get("nombre") or row.get("name"),
        "codigo": row.get("codigo") or row.get("ralfia_sku") or row.get("legacy_codigo"),
        "porcentaje_iva": row.get("porcentaje_iva"),
    }


def preflight_invoice_from_quote(
    quote_ref: str,
    *,
    entity_id: str | None = "pcdoctor",
    bodega_id: str | None = None,
    allow_pre_purchase: bool = False,
    line_mappings: list[dict[str, Any]] | None = None,
    bodega_preview: bool = True,
) -> dict[str, Any]:
    """Resolve a quote and return ready/needs_input questions for the agent."""
    from inneros_core_runtime.operational import quote_unify

    resolved = quote_unify.resolve_canonical_quote(str(quote_ref or "").strip())
    if not resolved.get("ok"):
        by_text = _find_quotes_by_text(str(quote_ref or ""))
        approved = [row for row in by_text if str(row.get("status") or "").lower() in APPROVED_QUOTE_STATUSES]
        chosen = None
        if len(by_text) == 1:
            chosen = by_text[0]
        elif len(approved) == 1:
            chosen = approved[0]
        if chosen:
            resolved = {"ok": True, "canonical_quote_id": chosen.get("quote_id"), "quote": chosen, "source": "text_search"}
        elif len(by_text) > 1:
            options = [_public_quote_option(row) for row in by_text]
            labels = ", ".join(f"{o.get('display_number') or o.get('quote_id')} ({o.get('title') or 'sin título'})" for o in options)
            return {
                "ok": True,
                "status": "needs_input",
                "error": "quote_ambiguous",
                "quote_ref": quote_ref,
                "missing": [{"field": "quote_ref", "type": "quote_disambiguation", "message": "Hay varias cotizaciones que coinciden.", "options": options}],
                "questions": [f"Encontré varias cotizaciones para “{quote_ref}”: {labels}. ¿Cuál quieres facturar?"],
                "assistant_message": f"Encontré varias cotizaciones para “{quote_ref}”: {labels}. ¿Cuál quieres facturar?",
            }
        else:
            return {
                "ok": True,
                "status": "blocked",
                "error": "quote_not_found",
                "quote_ref": quote_ref,
                "missing": [{"field": "quote_ref", "type": "quote_not_found", "message": "No encontré la cotización solicitada."}],
                "questions": [f"No encontré una cotización que coincida con “{quote_ref}”. ¿Me pasas el número o ID exacto?"],
                "assistant_message": f"No encontré una cotización que coincida con “{quote_ref}”. ¿Me pasas el número o ID exacto?",
            }

    quote = resolved.get("quote") or {}
    quote_id = resolved.get("canonical_quote_id") or quote.get("quote_id")
    quote_number = quote.get("display_number") or quote_id
    status = str(quote.get("status") or "").lower()
    missing: list[dict[str, Any]] = []
    questions: list[str] = []
    if status not in APPROVED_QUOTE_STATUSES:
        missing.append(
            {
                "field": "quote_approval",
                "type": "quote_not_approved",
                "message": f"La cotización {quote_number} está en estado {status or 'desconocido'}.",
                "options": ["aprobar", "cancelar"],
            }
        )
        questions.append(f"La cotización {quote_number} está en estado {status or 'desconocido'}. ¿La apruebo antes de facturar?")

    customer = _resolve_customer(quote, entity_id=entity_id)
    if customer.get("status") != "resolved":
        missing.append(customer["missing"])
        if customer.get("status") == "ambiguous":
            options = ", ".join(str(o.get("razon_social") or o.get("persona_id")) for o in customer["missing"].get("options", []))
            questions.append(f"Encontré varios clientes para {quote_number}: {options}. ¿Cuál es el correcto?")
        else:
            questions.append("No encontré al cliente en Contifico. ¿Me confirmas RUC/cédula, razón social y email para crearlo?")

    catalog = _catalog_items()
    mappings = list(line_mappings or [])
    raw_lines = quote.get("line_items") or []
    resolved_lines: list[dict[str, Any]] = []
    line_previews: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_lines):
        if not isinstance(raw, dict):
            continue
        merged = dict(raw)
        if idx < len(mappings) and isinstance(mappings[idx], dict):
            merged.update(mappings[idx])
        qty = merged.get("quantity", merged.get("cantidad", 1))
        price = merged.get("unit_price", merged.get("precio", 0))
        try:
            qty_f = float(qty or 0)
            price_f = float(price or 0)
        except (TypeError, ValueError):
            qty_f, price_f = 0.0, 0.0
        match = _match_catalog_line(merged, catalog)
        product = match.get("product") or {}
        pid = str(product.get("id") or product.get("contifico_product_id") or merged.get("producto_id") or merged.get("product_id") or "").strip()
        rate = _tax_rate_from(merged.get("porcentaje_iva", merged.get("iva_pct", merged.get("tax_rate"))))
        if rate is None:
            rate = _tax_rate_from(product.get("porcentaje_iva", product.get("iva_pct")))
        description = str(merged.get("description") or merged.get("descripcion") or product.get("nombre") or "").strip()
        if match.get("status") != "matched" or not pid:
            candidates = [_candidate_summary(row) for row in (match.get("candidates") or [])]
            missing.append(
                {
                    "field": f"lines[{idx}].producto_id",
                    "type": "product_mapping_required",
                    "line_index": idx,
                    "quote_line": {"descripcion": description, "cantidad": qty_f, "precio": price_f},
                    "message": f"La línea {idx + 1} de la cotización no tiene un producto Contifico confirmado.",
                    "options": candidates,
                }
            )
            questions.append(
                f"¿Qué producto de Contifico corresponde a la línea {idx + 1} ({description or 'sin descripción'}, cantidad {qty_f:g})?"
                + (f" Tengo estas opciones: {', '.join(str(c.get('nombre')) for c in candidates[:3])}." if candidates else "")
            )
            continue
        if rate is None:
            missing.append(
                {
                    "field": f"lines[{idx}].porcentaje_iva",
                    "type": "iva_rate_required",
                    "line_index": idx,
                    "producto_id": pid,
                    "message": "Falta confirmar la tarifa de IVA de la línea.",
                }
            )
            questions.append(f"¿Qué tarifa de IVA aplica al producto {description or pid} de la línea {idx + 1}?")
            continue
        if qty_f <= 0 or price_f < 0:
            missing.append(
                {
                    "field": f"lines[{idx}].cantidad_precio",
                    "type": "line_values_invalid",
                    "line_index": idx,
                    "message": "Cantidad debe ser mayor a cero y precio no puede ser negativo.",
                }
            )
            questions.append(f"La línea {idx + 1} ({description or pid}) tiene cantidad o precio inválido. ¿Me confirmas cantidad y precio unitario?")
            continue
        cost = merged.get("costo_unitario", merged.get("unit_cost", merged.get("costo")))
        resolved_line: dict[str, Any] = {
            "producto_id": pid,
            "cantidad": qty_f,
            "precio": price_f,
            "porcentaje_iva": rate,
            "descripcion": description or str(product.get("nombre") or "Servicio"),
        }
        if cost not in (None, ""):
            try:
                resolved_line["costo_unitario"] = float(cost)
            except (TypeError, ValueError):
                pass
        resolved_lines.append(resolved_line)
        line_previews.append({**resolved_line, "quote_line_index": idx})

    bodega = str(bodega_id or "").strip()
    if not bodega:
        warehouse = ops._default_warehouse(entity_id)
        bodega = str((warehouse or {}).get("id") or "")
    shortfalls: list[dict[str, Any]] = []
    provision_preview = None
    if resolved_lines and bodega:
        preflight = ops._stock_shortfalls(lines=resolved_lines, bodega_id=bodega, entity_id=entity_id)
        if preflight.get("ok"):
            shortfalls = preflight.get("shortfalls") or []
            names = {str(line.get("producto_id")): line.get("descripcion") for line in resolved_lines}
            for row in shortfalls:
                row["producto_nombre"] = names.get(str(row.get("producto_id"))) or row.get("producto_id")
        else:
            missing.append(
                {
                    "field": "stock_preflight",
                    "type": "stock_lookup_failed",
                    "message": "No pude verificar el stock en Contifico.",
                    "detail": preflight,
                }
            )
            questions.append("No pude verificar el stock en Contifico. ¿Quieres que reintente o revisemos la conexión?")
        if shortfalls:
            missing_cost = [row for row in shortfalls if row.get("costo_unitario") is None]
            product_names = ", ".join(str(row.get("producto_nombre") or row.get("producto_id")) for row in shortfalls)
            if not allow_pre_purchase:
                missing.append(
                    {
                        "field": "allow_pre_purchase",
                        "type": "stock_shortfall",
                        "message": "Hay faltantes de stock para las líneas resueltas.",
                        "shortfalls": shortfalls,
                        "options": ["reabastecer primero", "facturar antes de la compra"],
                    }
                )
                questions.append(
                    f"Falta stock de: {product_names}. ¿Reabastecemos primero o facturamos antes de la compra? "
                    "Si es antes de la compra, necesito el costo unitario explícito de cada producto."
                )
            elif missing_cost:
                questions.append(
                    f"Para facturar antes de la compra falta el costo unitario explícito de: {product_names}."
                )
            for row in missing_cost:
                missing.append(
                    {
                        "field": f"lines[{row.get('producto_id')}].costo_unitario",
                        "type": "pre_purchase_cost_required",
                        "producto_id": row.get("producto_id"),
                        "cantidad_faltante": row.get("cantidad_faltante"),
                        "message": "Costo unitario explícito obligatorio para provisión de stock.",
                    }
                )
            if allow_pre_purchase and not missing_cost:
                provision_preview = ops.ensure_stock_for_lines(
                    lines=resolved_lines,
                    bodega_id=bodega,
                    descripcion=f"Provisión para facturación de cotización {quote_number}",
                    dry_run=True,
                    entity_id=entity_id,
                )

    totals_preview = None
    if resolved_lines:
        try:
            calc = billing._calc_iva_lines(resolved_lines)
            totals_preview = {
                "subtotal": calc["subtotal"],
                "iva": calc["iva"],
                "total": calc["total"],
                "quote_total": float(quote.get("total") or 0),
                "difference_vs_quote": round(calc["total"] - float(quote.get("total") or 0), 2),
            }
        except ValueError as exc:
            missing.append({"field": "totals", "type": "totals_calculation_failed", "message": str(exc)})
            questions.append(f"No pude calcular los totales de la factura: {exc}. Revisemos las líneas.")

    ready = not missing and customer.get("status") == "resolved" and bool(resolved_lines)
    next_action = None
    if ready:
        next_action = {
            "capability_id": "contifico.invoice.pre_purchase.v1",
            "parameters": {
                "persona_id": customer.get("persona_id"),
                "lines": resolved_lines,
                "allow_pre_purchase": bool(allow_pre_purchase and shortfalls),
                "bodega_id": bodega or None,
                "descripcion": f"Factura desde cotización {quote_number}",
                "dry_run": True,
                "entity_id": entity_id or "pcdoctor",
            },
        }
    if ready:
        assistant_message = (
            f"La cotización {quote_number} está lista para facturar. "
            f"Cliente: {((customer.get('customer') or {}).get('razon_social') or customer.get('persona_id'))}. "
            f"Total calculado: ${(totals_preview or {}).get('total', 0):.2f}. "
            "Te muestro la vista previa; para emitir necesito tu confirmación explícita."
        )
    else:
        assistant_message = "Para facturar la cotización necesito que me confirmes: " + " ".join(questions)
    return {
        "ok": True,
        "status": "ready" if ready else ("needs_approval" if any(m.get("type") == "quote_not_approved" for m in missing) else "needs_input"),
        "quote": {
            "quote_id": quote_id,
            "display_number": quote_number,
            "status": status,
            "title": quote.get("title"),
            "total": quote.get("total"),
            "client_id": quote.get("client_id"),
            "client_name": quote.get("client_name"),
        },
        "resolved": {
            "persona_id": customer.get("persona_id") if customer.get("status") == "resolved" else None,
            "customer": customer.get("customer") if customer.get("status") == "resolved" else None,
            "bodega_id": bodega or None,
            "lines": line_previews,
            "totals": totals_preview,
            "shortfalls": shortfalls,
            "stock_provision_preview": provision_preview,
        },
        "missing": missing,
        "questions": questions,
        "assistant_message": assistant_message,
        "next_action": next_action,
    }


def invoice_from_quote(
    quote_ref: str,
    *,
    entity_id: str | None = "pcdoctor",
    bodega_id: str | None = None,
    allow_pre_purchase: bool = False,
    line_mappings: list[dict[str, Any]] | None = None,
    dry_run: bool = True,
    owner_approved: bool = False,
    approved_by: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Preflight a quote and execute the invoice only when fully resolved and approved."""
    preflight = preflight_invoice_from_quote(
        quote_ref,
        entity_id=entity_id,
        bodega_id=bodega_id,
        allow_pre_purchase=allow_pre_purchase,
        line_mappings=line_mappings,
    )
    if preflight.get("status") != "ready":
        return {**preflight, "executed": False, "dry_run": dry_run}
    resolved = preflight["resolved"]
    params = {
        "persona_id": resolved["persona_id"],
        "lines": resolved["lines"],
        "allow_pre_purchase": bool(allow_pre_purchase and resolved.get("shortfalls")),
        "bodega_id": resolved.get("bodega_id"),
        "descripcion": f"Factura desde cotización {preflight['quote']['display_number']}",
        "dry_run": dry_run,
        "owner_approved": owner_approved,
        "approved_by": approved_by,
        "idempotency_key": idempotency_key,
        "entity_id": entity_id or "pcdoctor",
    }
    if dry_run:
        preview = ops.invoice_with_pre_purchase(**{**params, "dry_run": True})
        return {**preflight, "executed": False, "dry_run": True, "preview": preview}
    result = ops.invoice_with_pre_purchase(**{**params, "dry_run": False})
    return {**preflight, "executed": bool(result.get("ok")), "dry_run": False, "result": result}
