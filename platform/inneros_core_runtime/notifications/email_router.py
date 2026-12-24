"""Enrutamiento inteligente de correo → módulo/agente local + seguimiento ops.

Reglas locales primero; Ollama solo si categoría ambigua. Aprende patrones
confirmados en Mongo (ralfia_email_routing_learned).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from raphiia_openai import mongo_store

ACTIONS_COL = "ralfia_email_actions"
LEARNED_COL = "ralfia_email_routing_learned"


def notify_email_owner_ntfy(
    doc: dict[str, Any],
    analysis: dict[str, Any],
    routing: dict[str, Any],
    *,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Push ntfy al owner cuando el correo es urgente u oportunidad (hackathon, high, human routing)."""
    if os.getenv("NOTIFY_EMAIL_OWNER_NTFY", "1").strip().lower() not in {"1", "true", "yes", "on"}:
        return {"ok": False, "skipped": "NOTIFY_EMAIL_OWNER_NTFY=0"}
    priority = str(routing.get("priority") or analysis.get("priority") or "normal").lower()
    subject = str(doc.get("subject") or "(sin asunto)")[:200]
    from_addr = str(doc.get("from_addr") or "")[:120]
    module = str(routing.get("module") or "")
    agent_id = str(routing.get("agent_id") or "")
    blob = f"{subject} {module}".lower()
    noteworthy = (
        priority in {"high", "critical", "urgent"}
        or routing.get("needs_human_routing")
        or "hackathon" in blob
        or "devpost" in blob
        or analysis.get("category") in {"hackathon", "funding", "incident", "security"}
    )
    if not noteworthy:
        return {"ok": False, "skipped": "not_noteworthy", "priority": priority}

    from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy
    from inneros_core_runtime.owner_push_tokens import public_base_url

    if priority in {"high", "critical", "urgent"} or routing.get("needs_human_routing"):
        title = "InnerOS · Correo urgente"
        pri = "max"
        tags = ["mailbox", "rotating_light"]
    else:
        title = "InnerOS · Oportunidad correo"
        pri = "high"
        tags = ["mailbox", "sparkles"]

    lines = [
        subject,
        f"De: {from_addr}",
        f"Módulo: {module or '?'} · {agent_id}",
        str(routing.get("next_step") or "")[:400],
    ]
    if task_id:
        lines.append(f"OPS: {task_id}")
    mail_id = str(doc.get("mail_id") or "")
    click = f"{public_base_url()}/owner-ops/?q={mail_id}" if mail_id else ""
    return ntfy.publish(
        "\n".join(x for x in lines if x),
        title=title,
        priority=pri,
        tags=tags,
        click=click,
    )

# category → agente, módulo, assignee ops, si crear tarea automática
CATEGORY_ROUTES: dict[str, dict[str, Any]] = {
    "factura": {
        "agent_id": "AG-17",
        "module": "contifico / facturación SRI",
        "assignee": "ralfia",
        "next_step": "Capturar clave SRI/PDF → validar en Contifico",
        "auto_task": True,
        "priority": "high",
    },
    "cotizacion": {
        "agent_id": "AG-38",
        "module": "quoteops / vero comercial",
        "assignee": "ralfia",
        "next_step": "Revisar cotización → QuoteOps o responder cliente",
        "auto_task": True,
        "priority": "high",
    },
    "pago": {
        "agent_id": "AG-18",
        "module": "cobranzas / CxC",
        "assignee": "ralfia",
        "next_step": "Registrar pago o conciliar cobranza",
        "auto_task": True,
        "priority": "high",
    },
    "transferencia": {
        "agent_id": "AG-08",
        "module": "finanzas / conciliación",
        "assignee": "ralfia",
        "next_step": "Conciliar transferencia con extracto",
        "auto_task": True,
        "priority": "normal",
    },
    "extracto": {
        "agent_id": "AG-08",
        "module": "finanzas / bancos",
        "assignee": "ralfia",
        "next_step": "Revisar extracto y conciliar movimientos",
        "auto_task": True,
        "priority": "normal",
    },
    "sri_fiscal": {
        "agent_id": "AG-17",
        "module": "contifico / SRI Ecuador",
        "assignee": "ralfia",
        "next_step": "Validar comprobante fiscal SRI",
        "auto_task": True,
        "priority": "high",
    },
    "fiscal_us": {
        "agent_id": "AG-08",
        "module": "finanzas / fiscal US",
        "assignee": "ralfia",
        "next_step": "Revisar aviso IRS — consultar contador si aplica",
        "auto_task": True,
        "priority": "normal",
    },
    "incidente": {
        "agent_id": "AG-31",
        "module": "ops / service guardian",
        "assignee": "ralfia",
        "next_step": "Confirmar incidente y asignar responsable",
        "auto_task": True,
        "priority": "high",
    },
    "contrato": {
        "agent_id": "AG-14",
        "module": "CRM / clientes",
        "assignee": "ralfia",
        "next_step": "Revisar contrato/licitación y vincular cliente",
        "auto_task": True,
        "priority": "normal",
    },
    "servicio_vencimiento": {
        "agent_id": "AG-36",
        "module": "ops / renovaciones",
        "assignee": "ralfia",
        "next_step": "Renovar servicio antes de suspensión",
        "auto_task": True,
        "priority": "normal",
    },
    "delivery_failure": {
        "agent_id": "AG-05",
        "module": "correo / deliverability",
        "assignee": "ralfia",
        "next_step": "Corregir dirección y reenviar",
        "auto_task": False,
        "priority": "low",
    },
}

FUNDING_KEYWORDS = (
    "grant", "funding", "crédito", "credit", "azure", "aws activate",
    "google cloud", "devpost", "hackathon", "startup program", "voucher",
)
CLIENT_DOC_KEYWORDS = (
    "adjunt", "documento", "enviar copia", "certificado", "RUC", "contrato firmado",
    "solicitud", "requerimiento", "pendiente de", "favor enviar",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _domain(from_addr: str) -> str:
    m = re.search(r"@([\w.\-]+)", from_addr or "")
    return (m.group(1) if m else "").lower()


def _lookup_learned(from_domain: str, category: str) -> dict[str, Any] | None:
    if not from_domain:
        return None
    row = mongo_store.get_db()[LEARNED_COL].find_one(
        {"from_domain": from_domain, "category": category, "active": True},
        {"_id": 0},
    )
    return row


def _routing_from_intelligence(decision: dict[str, Any]) -> dict[str, Any]:
    """Map email_intelligence.decide_email → routing dict for apply_routing."""
    actions = list(decision.get("suggested_actions") or [])
    next_step = actions[0] if actions else "Revisar correo"
    auto_task = bool(decision.get("create_ops_task"))
    doc_type = str(decision.get("document_type") or "")
    if doc_type in ("spam_newsletter", "fyi", "personal"):
        auto_task = False
    if str(decision.get("priority") or "") == "low":
        auto_task = False
    agent_id = str(decision.get("route_agent") or "AG-05")
    return {
        "agent_id": agent_id,
        "module": decision.get("route_module") or "correo",
        "assignee": "ralfia",
        "next_step": next_step,
        "auto_task": auto_task,
        "priority": decision.get("priority") or "normal",
        "routing_source": decision.get("analysis_source") or "email_intelligence_v1",
        "confidence": float(decision.get("confidence") or 0.85),
        "document_type": doc_type,
        "requires_human_approval": bool(decision.get("requires_human_approval")),
    }


def _merge_review_with_intelligence(review: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    merged = dict(review)
    merged["category"] = decision.get("category") or review.get("category")
    merged["priority"] = decision.get("priority") or review.get("priority")
    merged["document_type"] = decision.get("document_type")
    merged["document_intelligence"] = decision
    merged["extracted_fields"] = decision.get("extracted_fields")
    merged["suggested_actions"] = decision.get("suggested_actions") or review.get("suggested_actions")
    merged["requires_human_approval"] = decision.get("requires_human_approval")
    merged["analysis_source"] = decision.get("analysis_source") or review.get("analysis_source")
    if decision.get("rationale"):
        merged["summary"] = decision.get("rationale")
    return merged


def analyze_email_payload(payload: dict[str, Any]) -> dict[str, Any]:
    from raphiia_openai.notifications import email_intelligence, email_review

    review = email_review.analyze_email(payload)
    decision = email_intelligence.decide_email(payload, base_analysis=review)
    return {"ok": True, "review": review, "decision": decision}


def route_email(
    doc: dict[str, Any],
    analysis: dict[str, Any],
    *,
    use_local_model: bool = True,
) -> dict[str, Any]:
    """Decide agente/módulo y siguiente paso."""
    category = str(analysis.get("category") or "general")
    priority = str(analysis.get("priority") or "normal")
    subject = str(doc.get("subject") or "")
    body = str(doc.get("body_text") or doc.get("snippet") or "")
    from_addr = str(doc.get("from_addr") or "")
    blob = f"{subject} {body}".lower()
    from_domain = _domain(from_addr)

    learned = _lookup_learned(from_domain, category)
    if learned:
        return {
            "agent_id": learned.get("agent_id"),
            "module": learned.get("module"),
            "assignee": learned.get("assignee", "ralfia"),
            "next_step": learned.get("next_step"),
            "auto_task": learned.get("auto_task", True),
            "priority": learned.get("priority", priority),
            "routing_source": "learned",
            "confidence": 0.9,
        }

    route = dict(CATEGORY_ROUTES.get(category) or {})
    routing_source = "rules"

    if not route:
        if any(k in blob for k in FUNDING_KEYWORDS):
            route = {
                "agent_id": "AG-54",
                "module": "funding / créditos cloud",
                "assignee": "ralfia",
                "next_step": "Registrar oportunidad → save_funding_program",
                "auto_task": True,
                "priority": "normal",
            }
        elif any(k in blob for k in CLIENT_DOC_KEYWORDS):
            route = {
                "agent_id": "AG-38",
                "module": "comercial / documentos cliente",
                "assignee": "ralfia",
                "next_step": "Responder solicitud de documentos al cliente",
                "auto_task": True,
                "priority": "high",
            }
        elif "hackathon" in blob or "devpost" in blob:
            route = {
                "agent_id": "AG-53",
                "module": "hackathons / oportunidades",
                "assignee": "ralfia",
                "next_step": "Evaluar hackathon y preparar postulación",
                "auto_task": True,
                "priority": "normal",
            }

    confidence = 0.85 if route else 0.4

    if not route and use_local_model and priority in ("high", "normal"):
        local = _route_with_local_model(subject, body, from_addr)
        if local.get("agent_id"):
            route = local
            routing_source = "local_model"
            confidence = float(local.get("confidence") or 0.55)

    if not route:
        route = {
            "agent_id": "AG-05",
            "module": "correo / revisión manual",
            "assignee": "ralfia",
            "next_step": "Revisar correo — sin ruta clara; confirmar agente",
            "auto_task": False,
            "priority": priority,
            "needs_human_routing": True,
        }
        routing_source = "fallback"
        confidence = 0.3

    return {
        **route,
        "category": category,
        "from_domain": from_domain,
        "routing_source": routing_source,
        "confidence": confidence,
        "invoke_hint": f"invoke_agent('{route.get('agent_id')}')",
    }


def _route_with_local_model(subject: str, body: str, from_addr: str) -> dict[str, Any]:
    """Ollama local — solo routing, no ejecuta agente."""
    try:
        from raphiia_openai.local_model_router import run_local_model

        prompt = (
            "Clasifica este correo para RalfIA. Responde SOLO JSON válido:\n"
            '{"agent_id":"AG-XX","module":"...","next_step":"...","confidence":0.0-1.0}\n'
            "Agentes: AG-17 Contifico/facturas, AG-38 Vero/cotizaciones, AG-54 funding/credits, "
            "AG-53 hackathons, AG-18 cobranzas, AG-08 finanzas, AG-31 incidentes, AG-05 correo.\n\n"
            f"De: {from_addr}\nAsunto: {subject}\nCuerpo: {body[:1200]}"
        )
        result = run_local_model(task_type="routing", prompt=prompt, max_tokens=200, temperature=0.1)
        if not result.get("ok"):
            return {}
        text = str(result.get("content") or result.get("response") or "")
        m = re.search(r"\{[^{}]+\}", text, re.S)
        if not m:
            return {}
        parsed = json.loads(m.group(0))
        aid = str(parsed.get("agent_id") or "").upper()
        if not re.match(r"AG-\d+", aid):
            return {}
        return {
            "agent_id": aid,
            "module": parsed.get("module") or "general",
            "assignee": "ralfia",
            "next_step": parsed.get("next_step") or "Revisar y actuar",
            "auto_task": True,
            "priority": "normal",
            "confidence": float(parsed.get("confidence") or 0.55),
        }
    except Exception:
        return {}


def apply_routing(
    doc: dict[str, Any],
    analysis: dict[str, Any],
    routing: dict[str, Any],
    *,
    create_task: bool = True,
) -> dict[str, Any]:
    """Persiste acción + ops_task opcional para seguimiento."""
    mail_id = str(doc.get("mail_id") or "").strip()
    if not mail_id:
        return {"ok": False, "error": "mail_id_required"}

    security = analysis.get("security") or {}
    if security.get("verdict") == "block":
        return {"ok": True, "action_created": False, "reason": "email_blocked"}

    priority = routing.get("priority") or analysis.get("priority") or "normal"
    intel = analysis.get("document_intelligence") or {}
    skip_task = (
        not routing.get("auto_task")
        or analysis.get("category") in ("marketing", "security_code")
        or priority == "low"
        or analysis.get("document_type") in ("spam_newsletter", "fyi")
        or intel.get("create_ops_task") is False
    )

    action = {
        "mail_id": mail_id,
        "subject": str(doc.get("subject") or "")[:240],
        "from_addr": str(doc.get("from_addr") or "")[:200],
        "category": analysis.get("category"),
        "document_type": analysis.get("document_type") or routing.get("document_type"),
        "priority": priority,
        "agent_id": routing.get("agent_id"),
        "module": routing.get("module"),
        "next_step": routing.get("next_step"),
        "suggested_actions": analysis.get("suggested_actions") or intel.get("suggested_actions"),
        "extracted_fields": analysis.get("extracted_fields") or intel.get("extracted_fields"),
        "requires_human_approval": analysis.get("requires_human_approval") or routing.get("requires_human_approval"),
        "routing_source": routing.get("routing_source"),
        "confidence": routing.get("confidence"),
        "status": "pending",
        "task_id": None,
        "needs_human_routing": routing.get("needs_human_routing", False),
        "updated_at": _now(),
    }

    db = mongo_store.get_db()
    # One triage action per mail_id. Previously dismissed messages were excluded
    # here, so every re-scan inserted another dismissed copy and the collection
    # grew to millions of duplicate rows.
    existing = db[ACTIONS_COL].find_one({"mail_id": mail_id})
    action_oid = None
    if existing:
        action["created_at"] = existing.get("created_at") or _now()
        action["task_id"] = existing.get("task_id")
        prior_status = str(existing.get("status") or "pending")
        action["status"] = prior_status
        if prior_status == "dismissed":
            actionable = (
                str(priority).lower() in {"high", "critical", "urgent"}
                or bool(routing.get("needs_human_routing"))
                or bool(routing.get("requires_human_approval"))
            )
            if actionable:
                action["status"] = "pending"
        action_oid = existing["_id"]
        db[ACTIONS_COL].update_one({"_id": action_oid}, {"$set": action})
    else:
        action["created_at"] = _now()
        ins = db[ACTIONS_COL].insert_one(action)
        action_oid = ins.inserted_id

    task_result = None
    if create_task and not skip_task and not action.get("task_id"):
        try:
            from raphiia_openai import coordination_live

            title = f"[Correo/{routing.get('agent_id')}] {(doc.get('subject') or mail_id)[:100]}"
            steps = list(action.get("suggested_actions") or [])[:4]
            checklist = steps or [
                routing.get("next_step") or "Revisar correo",
                f"Agente sugerido: {routing.get('agent_id')} ({routing.get('module')})",
            ]
            checklist.append(f"mail_id: {mail_id}")
            if action.get("document_type"):
                checklist.insert(0, f"document_type: {action['document_type']}")
            task_result = coordination_live.create_ops_task(
                assignee=str(routing.get("assignee") or "ralfia"),
                title=title,
                checklist=checklist,
                priority=priority,
                from_agent=str(routing.get("agent_id") or "AG-05"),
                correlation_id=f"email:{mail_id}",
            )
            if task_result.get("ok") and task_result.get("task_id") and action_oid is not None:
                db[ACTIONS_COL].update_one(
                    {"_id": action_oid},
                    {"$set": {"task_id": task_result["task_id"], "updated_at": _now()}},
                )
        except Exception as exc:
            task_result = {"ok": False, "error": str(exc)[:180]}

    task_id = None
    if isinstance(task_result, dict) and task_result.get("task_id"):
        task_id = str(task_result["task_id"])
    elif action.get("task_id"):
        task_id = str(action.get("task_id"))
    ntfy_out = notify_email_owner_ntfy(doc, analysis, routing, task_id=task_id)

    return {
        "ok": True,
        "action_id": str(action_oid) if action_oid else None,
        "mail_id": mail_id,
        "agent_id": routing.get("agent_id"),
        "module": routing.get("module"),
        "task": task_result,
        "owner_ntfy": ntfy_out,
    }


def confirm_routing(
    mail_id: str,
    agent_id: str,
    *,
    module: str = "",
    next_step: str = "",
    from_domain: str = "",
    category: str = "",
) -> dict[str, Any]:
    """Aprende ruta confirmada por Rafael."""
    domain = from_domain or ""
    if not domain:
        doc = mongo_store.get_db().email_messages.find_one({"mail_id": mail_id}) or {}
        domain = _domain(str(doc.get("from_addr") or ""))
    cat = category or "general"
    record = {
        "from_domain": domain,
        "category": cat,
        "agent_id": agent_id.upper(),
        "module": module,
        "next_step": next_step,
        "assignee": "ralfia",
        "auto_task": True,
        "active": True,
        "confirmed_at": _now(),
    }
    mongo_store.get_db()[LEARNED_COL].update_one(
        {"from_domain": domain, "category": cat},
        {"$set": record},
        upsert=True,
    )
    mongo_store.get_db()[ACTIONS_COL].update_one(
        {"mail_id": mail_id},
        {"$set": {"agent_id": agent_id.upper(), "status": "confirmed", "updated_at": _now()}},
    )
    return {"ok": True, "learned": record}


def list_email_actions(*, status: str | None = None, limit: int = 20) -> dict[str, Any]:
    db = mongo_store.get_db()
    filt: dict[str, Any] = {}
    if status:
        filt["status"] = status
    rows = list(db[ACTIONS_COL].find(filt, {"_id": 0}).sort("updated_at", -1).limit(max(1, min(limit, 100))))
    return {"ok": True, "count": len(rows), "actions": rows}


def intelligence_summary(*, limit: int = 50) -> dict[str, Any]:
    from collections import Counter

    db = mongo_store.get_db()
    cap = max(5, min(limit, 200))
    pending = list(
        db[ACTIONS_COL].find({"status": "pending"}, {"_id": 0, "document_type": 1, "category": 1, "priority": 1, "agent_id": 1})
        .sort("updated_at", -1)
        .limit(cap)
    )
    by_type = Counter(str(r.get("document_type") or r.get("category") or "?") for r in pending)
    by_agent = Counter(str(r.get("agent_id") or "?") for r in pending)
    noise = db[ACTIONS_COL].count_documents({"status": "pending", "document_type": {"$in": ["spam_newsletter", "fyi"]}})
    high = db[ACTIONS_COL].count_documents({"status": "pending", "priority": "high", "document_type": {"$nin": ["spam_newsletter", "fyi"]}})
    return {
        "ok": True,
        "pending_total": db[ACTIONS_COL].count_documents({"status": "pending"}),
        "pending_high": high,
        "pending_noise_types": noise,
        "by_document_type": dict(by_type.most_common(20)),
        "by_agent": dict(by_agent.most_common(15)),
        "samples": pending[: min(10, cap)],
    }


def process_mail_id(mail_id: str, *, create_task: bool = False, hydrate: bool = True) -> dict[str, Any]:
    from raphiia_openai.notifications import email_review

    review = email_review.get_review(mail_id, hydrate=hydrate)
    if not review.get("ok"):
        return {"ok": False, "error": review.get("error") or "mail_not_found", "mail_id": mail_id}
    msg = review.get("message") or {}
    return process_email_intelligence(msg, create_task=create_task, analysis=review.get("analysis"))


def process_email_intelligence(
    doc: dict[str, Any],
    *,
    create_task: bool = True,
    analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pipeline completo: seguridad → análisis documental → routing → captura."""
    from raphiia_openai.notifications import email_intelligence, email_review

    review = analysis if analysis is not None else email_review.analyze_email(doc)
    decision = email_intelligence.decide_email(doc, base_analysis=review)
    analysis = _merge_review_with_intelligence(review, decision)
    security = None
    try:
        from raphiia_openai.notifications import email_security

        security = email_security.scan_email_message(doc)
        analysis["security"] = security
    except Exception as exc:
        analysis["security"] = {"ok": False, "error": str(exc)[:120]}

    routing = _routing_from_intelligence(decision)
    if routing.get("confidence", 0) < 0.5 or not routing.get("agent_id"):
        routing = route_email(doc, analysis)
    analysis["routing"] = routing

    capture = None
    if security and security.get("verdict") != "block":
        try:
            from raphiia_openai.notifications import email_document_capture

            capture = email_document_capture.capture_from_email(doc, analysis=analysis, security=security)
        except Exception as exc:
            capture = {"ok": False, "error": str(exc)[:120]}

    routed = apply_routing(doc, analysis, routing, create_task=create_task)

    mail_id = str(doc.get("mail_id") or "")
    if mail_id:
        mongo_store.get_db().email_messages.update_one(
            {"mail_id": mail_id},
            {"$set": {"ralfia_review": analysis, "ralfia_intelligence_at": _now()}},
        )

    return {
        "ok": True,
        "mail_id": mail_id,
        "analysis": analysis,
        "security_verdict": (security or {}).get("verdict"),
        "routing": routing,
        "capture": capture,
        "action": routed,
    }
