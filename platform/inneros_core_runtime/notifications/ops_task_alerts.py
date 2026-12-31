"""WhatsApp alerts for ops tasks and Dev Swarm worker outcomes."""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any

from raphiia_openai import ralfia_time
from raphiia_openai.notifications.evolution_client import send_alert_whatsapp
from raphiia_openai.notifications.settings import NOTIFY_COOLDOWN_SEC

NOTIFY_OPS_TASKS = os.getenv("NOTIFY_OPS_TASKS", "1") == "1"
_PAID_IDE_PROVIDERS = frozenset(
    {"cursor", "codex", "antigravity", "gemini", "chatgpt", "meta", "muse", "kiro"}
)


def _whatsapp_enabled() -> bool:
    """Default off: owner notifications go to Home Assistant, then email."""
    return os.getenv("INNEROS_WHATSAPP_NOTIFICATIONS", "0").strip().lower() in {"1", "true", "yes", "on"}


def _ha_then_email(
    task: dict[str, Any],
    *,
    body: str,
    provider: str,
    email_subject: str,
) -> dict[str, Any]:
    from inneros_core_runtime.notifications import ops_ha_owner_auth as ops_ha

    tid = str(task.get("task_id") or "")
    if ops_ha.ha_auth_enabled():
        ha_out = ops_ha.notify_companion_scout_alert(
            title=email_subject[:120],
            message=body[:3500],
        )
        if ha_out.get("ok"):
            return {"ok": True, "delivery_mode": "ha_companion_ops", "ha": ha_out, "task_id": tid}
    return _notify_ops_auth_email_fallback(task, body=body, provider=provider, tid=tid)
TERMINAL_OPS = frozenset({"completed", "failed", "blocked", "partial", "cancelled", "superseded"})
NOTIFY_CURSOR_CLAIM = os.getenv("NOTIFY_CURSOR_AWAITING_CLAIM", "1") == "1"
NOTIFY_OPS_CREATE_AUTH = os.getenv("NOTIFY_OPS_CREATE_AUTHORIZATION", "1") == "1"
NOTIFY_OPS_INTERNAL_BRIEF = os.getenv("NOTIFY_OPS_INTERNAL_CREATE", "0") == "1"  # reload via _internal_brief_enabled()
NOTIFY_VERIFICATION = os.getenv("NOTIFY_OPS_VERIFICATION", "1") == "1"

_STATE: dict[str, Any] = {"cooldowns": {}, "sent": []}


def _dedupe_key(kind: str, payload: str) -> str:
    return hashlib.sha256(f"{kind}:{payload}".encode()).hexdigest()[:16]


def _can_send(kind: str, key: str, *, force: bool = False) -> bool:
    if force:
        return True
    now = time.time()
    cd = _STATE.setdefault("cooldowns", {})
    last = float(cd.get(f"{kind}:{key}", 0))
    if now - last < NOTIFY_COOLDOWN_SEC:
        return False
    if key in set(_STATE.get("sent", [])):
        return False
    return True


def _mark_sent(kind: str, key: str) -> None:
    _STATE.setdefault("cooldowns", {})[f"{kind}:{key}"] = time.time()
    sent = _STATE.setdefault("sent", [])
    sent.append(key)
    _STATE["sent"] = sent[-200:]


def title_short(task: dict[str, Any]) -> str:
    return str(task.get("title") or "ops task")[:80]


def _format_task_line(task: dict[str, Any]) -> str:
    tid = str(task.get("task_id") or "?")
    title = str(task.get("title") or "")[:90]
    assignee = str(task.get("assignee") or "?")
    owner = str(task.get("owner") or "?")
    repo = str(task.get("related_project") or task.get("repo") or "")
    repo_line = f"\nRepo: {repo}" if repo else ""
    return f"{tid}\n{title}\nOwner: {owner} · Assignee: {assignee}{repo_line}"


def _owner_auth_sent_mongo(task_id: str) -> bool:
    tid = (task_id or "").strip()
    if not tid:
        return False
    try:
        from raphiia_openai import mongo_store
        from inneros_core_runtime.coordination_live import OPS_TASKS_COL

        row = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"owner_whatsapp_auth_sent_at": 1})
        return bool(row and row.get("owner_whatsapp_auth_sent_at"))
    except Exception:
        return False


def _mark_owner_auth_sent_mongo(task_id: str) -> None:
    tid = (task_id or "").strip()
    if not tid:
        return
    try:
        from datetime import datetime, timezone
        from raphiia_openai import mongo_store
        from inneros_core_runtime.coordination_live import OPS_TASKS_COL

        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {"$set": {"owner_whatsapp_auth_sent_at": datetime.now(timezone.utc).isoformat()}},
        )
    except Exception:
        pass


def owner_ntfy_delivered(task_id: str) -> bool:
    tid = str(task_id or "").strip()
    if not tid:
        return False
    try:
        from inneros_core_runtime import owner_push_history as inbox

        for row in inbox.list_inbox(limit=25, kinds=["auth_request"]):
            if str(row.get("task_id") or "") == tid and str(row.get("ntfy_id") or "").strip():
                return True
    except Exception:
        pass
    return False


def owner_claim_duplicate_suppressed(task_id: str) -> bool:
    """Evita ping claim duplicado salvo auth Mongo sin entrega ntfy (reintento)."""
    tid = str(task_id or "").strip()
    if not tid:
        return False
    if owner_ntfy_delivered(tid):
        return True
    try:
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

        row = ops_pending.get_by_task_id(tid)
        if row and str(row.get("status") or "").lower() in {"pending", "cancel_requested"}:
            return True
    except Exception:
        pass
    if _owner_auth_sent_mongo(tid) and not owner_ntfy_delivered(tid):
        return False
    return owner_auth_notified(tid)


def owner_auth_notified(task_id: str) -> bool:
    tid = str(task_id or "").strip()
    if not tid:
        return False
    if tid in set(_STATE.get("sent", [])):
        return True
    try:
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending
        row = ops_pending.get_by_task_id(tid)
        if row and str(row.get("status") or "").lower() in {"pending", "cancel_requested"}:
            return True
    except Exception:
        pass
    return _owner_auth_sent_mongo(tid)



def _notify_ops_auth_email_fallback(
    task: dict[str, Any],
    *,
    body: str,
    provider: str,
    tid: str,
) -> dict[str, Any]:
    """When Evolution/WhatsApp is down, reach owner via email (same CONFIRMAR/CANCELAR semantics)."""
    import os

    if os.getenv("NOTIFY_OPS_AUTH_EMAIL_FALLBACK", "1").strip().lower() in {"0", "false", "no", "off"}:
        return {"ok": False, "skipped": "email_fallback_disabled"}
    raw = (
        os.getenv("RALFIA_OPS_AUTH_EMAIL_TO")
        or os.getenv("INNEROS_ADMIN_EMAILS")
        or os.getenv("NOTIFY_EMAIL_TO")
        or ""
    ).strip()
    to_addr = raw.split(",")[0].strip() if raw else ""
    if not to_addr:
        return {"ok": False, "skipped": "no_owner_email_configured"}
    short = tid.replace("ops_", "")[:6]
    subject = f"[RalfIA OPS] Autorización {provider.upper()} · {short}"
    email_body = (
        f"{body}\n\n"
        f"---\n"
        f"WhatsApp no disponible; responde a este correo o usa MCP:\n"
        f"• CONFIRMAR {short}\n"
        f"• CANCELAR {short}\n"
        f'• cursor_authorize_ops_task(task_id="{tid}")\n'
    )
    from inneros_core_runtime.notifications.email_client import send_email

    sent = send_email(
        to_addr=to_addr,
        subject=subject,
        body=email_body,
        idempotency_key=f"ops_auth_email:{tid}",
        dedupe_window_seconds=3600,
    )
    return {"ok": bool(sent.get("ok")), "channel": "email", "email": sent, "task_id": tid}

def _internal_brief_enabled() -> bool:
    import os

    return os.getenv("NOTIFY_OPS_INTERNAL_CREATE", "0").strip().lower() in {"1", "true", "yes", "on"}


def _owner_auth_telegram_direct_enabled() -> bool:
    """Telegram on create only when enabled and not suppressed by ha_companion primary."""
    if not os.getenv("NOTIFY_OPS_TELEGRAM_DIRECT_ON_CREATE", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return False
    try:
        from inneros_core_runtime.notifications import ops_ha_push_budget as budget

        if budget.ops_primary_channel() == "ha_companion" and not budget.telegram_secondary_enabled():
            return False
    except Exception:
        pass
    return True


def _synthetic_ops_task_skip(task: dict[str, Any]) -> str | None:
    """Never ask the owner to authorize fixtures, canaries, or read-only smoke tasks."""
    source_message_id = str(task.get("source_message_id") or "").strip()
    if source_message_id.startswith("msg_test"):
        return "synthetic_source_message"
    if str(task.get("task_class") or "") == "coordination_canary":
        return "coordination_canary"
    lane = str(task.get("execution_lane") or "").lower()
    if lane == "canary":
        return "canary_lane"
    correlation = str(task.get("correlation_id") or "").lower()
    if correlation.startswith("fixture:") or "synthetic" in correlation:
        return "synthetic_correlation"
    if str(task.get("from_agent") or "") in {"ops_quad_lane_canary", "cursor_overnight"}:
        return "automated_smoke_producer"
    title = str(task.get("title") or "")
    if title.startswith("[quad-canary]") or title.startswith("[phase3]"):
        return "quad_canary_title"
    if str(task.get("task_class") or "") == "verification" and "solo lectura" in str(task.get("objective") or "").lower():
        return "read_only_verification"
    if task.get("suppress_owner_whatsapp_auth") is True:
        return "suppress_flag"
    return None


def _notify_ops_tasks_enabled() -> bool:
    return os.getenv("NOTIFY_OPS_TASKS", "1").strip().lower() in {"1", "true", "yes", "on"}


def _notify_create_auth_enabled() -> bool:
    return os.getenv("NOTIFY_OPS_CREATE_AUTHORIZATION", "1").strip().lower() in {"1", "true", "yes", "on"}


def _task_paid_ide_provider(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    return str(
        task.get("assignee")
        or task.get("preferred_provider")
        or payload.get("preferred_provider")
        or ""
    ).strip().lower()


_CANARY_FROM_AGENTS = frozenset(
    {"inneros_fleet_canary_matrix", "inneros_node_e2e", "ops_quad_lane_canary", "cursor_overnight"}
)


def owner_must_be_pinged_on_create(task: dict[str, Any]) -> bool:
    """CREATE_AUTHORIZATION=0 silences canaries; paid IDE still must ping Rafael."""
    if _notify_create_auth_enabled():
        return True
    if _synthetic_ops_task_skip(task):
        return False
    from_agent = str(task.get("from_agent") or "").strip().lower()
    if from_agent in _CANARY_FROM_AGENTS:
        return False
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    paid = _task_paid_ide_provider(task) in _PAID_IDE_PROVIDERS
    approval = task.get("owner_approval_required") is True or payload.get("owner_approval_required") is True
    return bool(paid or approval)


def notify_ops_owner_authorization_request(
    task: dict[str, Any],
    *,
    binding: dict[str, Any] | None = None,
    source_agent: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Telegram + Alexa al crear ops task: mismo registro, primera decisión gana."""
    if not _notify_ops_tasks_enabled():
        return {"ok": False, "skipped": "notifications_disabled"}
    if not owner_must_be_pinged_on_create(task):
        return {"ok": False, "skipped": "create_auth_disabled"}

    from inneros_core_runtime import ops_owner_auth_policy as ooap
    from inneros_core_runtime.notifications import inneros_ntfy_client as _ntfy
    from inneros_core_runtime.notifications import inneros_owner_push as _iop
    from inneros_core_runtime.notifications import ops_ha_owner_auth as ops_ha

    ha_primary = ops_ha.ha_auth_enabled() and not _iop.is_primary()
    inneros_primary = _iop.is_primary() and _ntfy.configured()
    telegram_ok = False
    try:
        from inneros_core_runtime.notifications import telegram_client as _tg

        telegram_ok = bool(_tg.telegram_enabled() and _tg.configured())
    except Exception:
        telegram_ok = False
    if not telegram_ok and not ha_primary and not inneros_primary:
        return {
            "ok": False,
            "skipped": "no_owner_push_channel",
            "task_id": str(task.get("task_id") or ""),
        }

    skip = _synthetic_ops_task_skip(task)
    if skip:
        return {"ok": False, "skipped": skip, "task_id": str(task.get("task_id") or "")}

    title = str(task.get("title") or "")
    lane = str(task.get("execution_lane") or "").strip().lower()
    if title.startswith("[Correo/") or lane == "email_intelligence":
        return {"ok": False, "skipped": "email_intelligence_no_ide_auth", "task_id": str(task.get("task_id") or "")}

    from inneros_core_runtime.execution_binding import (
        owner_execution_summary,
        resolve_execution_binding,
    )

    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    preferred = str(task.get("preferred_provider") or payload.get("preferred_provider") or "").strip().lower()
    if preferred in {"dev_swarm", "local-dev-swarm", "local-amd-5", "ralfia"} or "local_dev_swarm" in set(task.get("tags") or []):
        return {"ok": False, "skipped": "local_dev_swarm_no_owner_auth", "task_id": str(task.get("task_id") or "")}

    binding = binding or resolve_execution_binding(task)
    summary = owner_execution_summary(task, binding)
    alert_kind = str(summary.get("owner_whatsapp_alert_kind") or "internal_fix")
    is_internal_carril = title.startswith("[Carril ") and "· interno" in title
    provider = str(summary.get("provider") or task.get("assignee") or "?")
    prov_norm = provider.strip().lower()
    ha_owner_gate = (
        str(task.get("human_task_id") or "").upper().startswith("HA-")
        or bool(payload.get("headless_auto") or payload.get("ha_companion_ops"))
        or prov_norm in _PAID_IDE_PROVIDERS
        or str(task.get("status") or "") == "awaiting_owner_authorization"
    )
    if alert_kind == "internal_ready":
        if not is_internal_carril and not _internal_brief_enabled() and not NOTIFY_OPS_INTERNAL_BRIEF:
            if not (ha_primary and ha_owner_gate):
                return {"ok": False, "skipped": "internal_runner_no_owner_gate"}
    if is_internal_carril:
        icon = "🏠"
        headline = title.split("]")[0].replace("[", "").strip()
    elif title.startswith("[Competencia/Externo"):
        icon = "🛂"
        headline = f"EXTERNO · {provider.upper()}"
    elif ha_primary and prov_norm in _PAID_IDE_PROVIDERS:
        icon = "🛂"
        headline = f"{prov_norm.upper()} · autorizar OPS"
    elif alert_kind == "internal_ready":
        icon = "⚙️"
        headline = "OPS interna (Dev Swarm/local)"
    elif alert_kind == "internal_fix":
        icon = "🚧"
        headline = "OPS · carril interno bloqueado (contrato)"
    else:
        icon = "🛂"
        headline = "OPS · autorización requerida"

    tid = str(task.get("task_id") or "")
    if owner_auth_notified(tid) and owner_ntfy_delivered(tid):
        return {"ok": False, "skipped": "already_notified_on_create", "task_id": tid}
    if owner_auth_notified(tid) and not owner_ntfy_delivered(tid):
        force = True
    objective = str(task.get("objective") or task.get("title") or "")[:280]
    why = str(summary.get("why_not_internal") or "")[:320]
    action = str(summary.get("owner_action_hint") or "")[:240]
    internal_alt = str(summary.get("internal_alternative") or "")[:240]
    if alert_kind == "external_spend":
        spends = "Esta tarea *gasta créditos* del agente IDE al ejecutar."
        detail = f"\nPor qué no runner interno: {why}\n{action}\n{internal_alt}"
    elif alert_kind == "internal_fix":
        spends = "Bloqueo de *ruta interna*; no es autorización de consumo externo ni gasto de créditos IDE."
        detail = f"\nPor qué no runner interno: {why}\n{internal_alt}\nAcción: registra `repo` owner/repo y reintenta."
    elif ha_primary and prov_norm in _PAID_IDE_PROVIDERS:
        spends = f"Esta tarea ejecutará *{prov_norm.upper()}* tras autorizar (headless en Intel)."
        detail = f"\n{action}" if action else ""
    else:
        spends = "Carril *interno* (no gasta Cursor/Codex/Antigravity)."
        detail = ""
    short = tid.replace("ops_", "")[:6]
    related: list[dict[str, Any]] = []
    corr = str(task.get("correlation_id") or "").strip()
    if corr:
        try:
            from inneros_core_runtime.coordination_live import OPS_TASKS_COL
            from raphiia_openai import mongo_store

            related = list(
                mongo_store.get_db()[OPS_TASKS_COL]
                .find({"correlation_id": corr}, {"_id": 0, "task_id": 1, "status": 1, "assignee": 1, "human_task_id": 1})
                .sort("updated_at", -1)
                .limit(12)
            )
        except Exception:
            related = []
    from inneros_core_runtime import human_task_id as hti

    if not task.get("human_task_id"):
        task = {**task, "human_task_id": hti.resolve_human_task_id_for_create(task), "task_alias": hti.resolve_human_task_id_for_create(task)}
    body = hti.format_whatsapp_owner_body(
        task=task,
        headline=f"{icon} {headline}",
        provider=provider,
        objective=objective,
        spends=spends,
        detail=detail,
        alert_kind=alert_kind,
        short_ops_suffix=short,
        related=related,
    )
    tg_body = hti.format_telegram_owner_body(
        task=task,
        headline=f"{icon} {headline}",
        provider=provider,
        objective=objective,
        spends=spends,
        detail=detail,
        alert_kind=alert_kind,
        short_ops_suffix=short,
        related=related,
    )
    alias = str(task.get("human_task_id") or tid)
    key = _dedupe_key("owner_auth", alias)
    if not _can_send("owner_auth", alias, force=force):
        return {"ok": False, "skipped": "cooldown_or_dedupe", "task_id": tid, "human_task_id": alias}

    if inneros_primary:
        push_out = _iop.notify_ops_owner_authorization(
            task,
            summary=summary,
            headline=f"{icon} {headline}",
            body=body,
        )
        ntfy_ok = bool((push_out.get("ntfy") or {}).get("ok")) or bool((push_out.get("ntfy") or {}).get("id"))
        if push_out.get("ok") and (ntfy_ok or not ooap.requires_owner_pwa_authorization(task)):
            _mark_sent("owner_auth", alias)
            _mark_owner_auth_sent_mongo(tid)
        return {
            "ok": bool(push_out.get("ok")),
            "result": push_out.get("ntfy") or push_out,
            "inneros_push": push_out,
            "task_id": tid,
            "summary": summary,
            "delivery_mode": push_out.get("delivery_mode") or "inneros_push",
            "poll_message_id": "",
            "email_fallback": None,
        }

    ha_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    tg_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    decision_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    try:
        from inneros_core_runtime import ops_owner_decision_registry as decisions

        decision_out = decisions.publish_decision_request(task)
    except Exception as exc:
        decision_out = {"ok": False, "error": str(exc)[:200]}

    direct_tg = _owner_auth_telegram_direct_enabled()
    if telegram_ok and direct_tg:
        try:
            from inneros_core_runtime.notifications import telegram_client as tg

            tg_out = tg.send_message(
                tg_body,
                reply_markup=tg.ops_auth_inline_keyboard(tid),
                parse_mode="Markdown",
            )
        except Exception as exc:
            tg_out = {"ok": False, "error": str(exc)[:200]}
    elif telegram_ok:
        tg_out = {"ok": False, "skipped": "telegram_deferred_to_atlas_observer"}
    else:
        tg_out = {"ok": False, "skipped": "telegram_unconfigured"}

    if ha_primary:
        ha_out = ops_ha.notify_ops_owner_ha_authorization(
            task,
            summary=summary,
            headline=f"{icon} {headline}",
            body=body,
        )

    modes: list[str] = []
    if decision_out.get("ok"):
        modes.append("alexa_shared_registry")
    if ha_out.get("ok"):
        modes.append("ha_companion_ops")
    if tg_out.get("ok"):
        modes.append("telegram")

    owner_reached = bool(ha_out.get("ok") or tg_out.get("ok"))
    # Registry Alexa is additive; it does not replace Companion push for paid IDE auth.
    registry_only_ok = False
    if owner_reached or registry_only_ok:
        _mark_sent("owner_auth", alias)
        _mark_owner_auth_sent_mongo(tid)
        delivery = "+".join(modes) if modes else ("alexa_shared_registry" if registry_only_ok else "unreachable")
        primary = tg_out if tg_out.get("ok") else (ha_out if ha_out.get("ok") else decision_out)
        return {
            "ok": True,
            "result": primary,
            "ha_companion": ha_out,
            "telegram": tg_out,
            "decision_registry": decision_out,
            "task_id": tid,
            "summary": summary,
            "delivery_mode": delivery,
            "poll_message_id": "",
            "email_fallback": None,
        }

    if alert_kind != "external_spend":
        return {
            "ok": False,
            "skipped": "internal_no_owner_auth_channel",
            "task_id": tid,
            "summary": summary,
            "delivery_mode": "none",
        }

    delivered = _ha_then_email(
        task,
        body=body,
        provider=provider,
        email_subject=f"[RalfIA OPS] Autorización {provider.upper()} · {short}",
    )
    ok = bool(delivered.get("ok"))
    if ok:
        _mark_sent("owner_auth", alias)
        _mark_owner_auth_sent_mongo(tid)
    return {
        "ok": ok,
        "result": delivered,
        "task_id": tid,
        "summary": summary,
        "delivery_mode": delivered.get("delivery_mode") or "unreachable",
        "poll_message_id": "",
        "email_fallback": delivered if delivered.get("channel") == "email" else None,
    }


_AWAITING_CLAIM_STATUSES = frozenset(
    {
        "awaiting_cursor_claim",
        "awaiting_codex_claim",
        "awaiting_antigravity_claim",
        "awaiting_gemini_claim",
        "awaiting_chatgpt_claim",
        "awaiting_meta_claim",
        "awaiting_kiro_claim",
        "awaiting_ide_claim",
    }
)


def notify_cursor_awaiting_claim(
    task: dict[str, Any],
    *,
    previous_status: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Avisa al owner por WhatsApp cuando una ops task IDE espera claim (sin runner interno)."""
    if not _notify_ops_tasks_enabled() or not NOTIFY_CURSOR_CLAIM:
        return {"ok": False, "skipped": "notifications_disabled"}

    from inneros_core_runtime.execution_binding import requires_external_owner_authorization, resolve_execution_binding

    binding = resolve_execution_binding(task)
    if not requires_external_owner_authorization(task, binding):
        return {"ok": False, "skipped": "internal_task_no_ide_claim_gate"}

    status = str(task.get("status") or "").lower()
    if status not in _AWAITING_CLAIM_STATUSES and not force:
        return {"ok": False, "skipped": f"status_not_awaiting:{status}"}

    prev = (previous_status or "").lower()
    if prev == status and not force:
        return {"ok": False, "skipped": "no_status_change"}

    tid = str(task.get("task_id") or "")
    if not force and owner_claim_duplicate_suppressed(tid):
        return {"ok": False, "skipped": "already_notified_on_create", "task_id": tid}

    provider = str(task.get("preferred_provider") or task.get("assignee") or "cursor").lower()
    corr = str(task.get("correlation_id") or "").strip()
    from inneros_core_runtime import interactive_ops_runner as ior

    model = ior.pinned_model(provider) or "env"
    if provider == "codex" or status == "awaiting_codex_claim":
        hint = f"MCP codex_owner_order correlación {corr}" if corr else "codex_owner_order"
        title = "Codex OPS en espera"
        extra = "Owner: autoriza vía Telegram o Alexa (gasta créditos Codex al ejecutar)."
    elif provider == "antigravity" or status == "awaiting_antigravity_claim":
        hint = f"MCP antigravity_owner_order correlación {corr}" if corr else "antigravity_owner_order"
        title = "Antigravity OPS en espera"
        extra = "Owner: autoriza vía Telegram o Alexa (gasta créditos Antigravity/Gemini al ejecutar)."
    elif provider == "gemini" or status == "awaiting_gemini_claim":
        hint = f"MCP gemini_owner_order correlación {corr}" if corr else "gemini_owner_order"
        title = "Gemini OPS en espera"
        extra = "Owner: autoriza vía Telegram o Alexa (gasta créditos Gemini al ejecutar)."
    elif provider == "meta" or status == "awaiting_meta_claim":
        hint = f"MCP meta_owner_order correlación {corr}" if corr else "meta_owner_order"
        title = "Meta/Muse OPS en espera"
        extra = "Owner: autoriza vía Telegram o Alexa (gasta la suscripción Meta/Muse al ejecutar)."
    elif provider == "kiro" or status == "awaiting_kiro_claim":
        hint = f"MCP kiro_owner_order correlación {corr}" if corr else "kiro_owner_order"
        title = "Kiro OPS en espera"
        extra = "Owner: autoriza vía Telegram o Alexa (gasta créditos promocionales Kiro; caducan ~48h)."
    else:
        hint = f"procede cursor {corr}" if corr else "procede cursor"
        title = "Cursor OPS en espera"
        extra = f"Owner: responde *{hint}* y luego *confirmar co_…* (gasta créditos Cursor al ejecutar)."
    body = (
        f"🖱️ RalfIA · {title}\n"
        f"{_format_task_line(task)}\n"
        f"Agente: {provider} · Modelo: {model}\n"
        f"{extra}\n"
        f"Puedes autorizar cuando quieras; la tarea espera (Temporal ~7 días).\n"
        f"{ralfia_time.format_log()}"
    )
    key = _dedupe_key("cursor_claim", f"{task.get('task_id')}:{status or 'resend'}")
    if not _can_send("cursor_claim", key, force=force):
        return {"ok": False, "skipped": "cooldown_or_dedupe"}

    if _whatsapp_enabled():
        result = send_alert_whatsapp(body, prefix_node=True)
        if result.get("ok"):
            _mark_sent("cursor_claim", key)
        return {"ok": bool(result.get("ok")), "result": result, "task_id": task.get("task_id"), "status": status}
    delivered = _ha_then_email(
        task,
        body=body,
        provider=provider,
        email_subject=f"RalfIA · {title}",
    )
    if delivered.get("ok"):
        _mark_sent("cursor_claim", key)
    return {
        "ok": bool(delivered.get("ok")),
        "result": delivered,
        "task_id": task.get("task_id"),
        "status": status,
        "delivery_mode": delivered.get("delivery_mode"),
    }


def resend_awaiting_claim_notification(task: dict[str, Any]) -> dict[str, Any]:
    """Owner asked to re-ping Muse/Meta/Cursor claim. Clears local dedupe for this task."""
    tid = str(task.get("task_id") or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    sent = [k for k in (_STATE.get("sent") or []) if tid not in str(k)]
    _STATE["sent"] = sent
    cd = _STATE.setdefault("cooldowns", {})
    for k in list(cd):
        if tid in str(k):
            cd.pop(k, None)
    try:
        from datetime import datetime, timezone
        from raphiia_openai import mongo_store
        from inneros_core_runtime.coordination_live import OPS_TASKS_COL

        db = mongo_store.get_db()
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid},
            {
                "$unset": {"owner_whatsapp_auth_sent_at": ""},
                "$set": {"owner_auth_resend_at": datetime.now(timezone.utc).isoformat()},
            },
        )
    except Exception:
        pass
    return notify_cursor_awaiting_claim(task, previous_status="", force=True)


def notify_ops_transition(
    task: dict[str, Any],
    *,
    previous_status: str | None = None,
    actor: str | None = None,
    blocker: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send WhatsApp when an ops task reaches a terminal or verification state."""
    if not NOTIFY_OPS_TASKS:
        return {"ok": False, "skipped": "NOTIFY_OPS_TASKS=0"}

    status = str(task.get("status") or "").lower()
    notify = status in TERMINAL_OPS or (status == "verification" and NOTIFY_VERIFICATION)
    if not notify:
        return {"ok": False, "skipped": f"status_not_notifiable:{status}"}

    prev = (previous_status or "").lower()
    if prev == status:
        return {"ok": False, "skipped": "no_status_change"}

    icon = {"completed": "✅", "verification": "🔍", "partial": "🟡", "failed": "❌", "blocked": "⛔"}.get(
        status, "ℹ️"
    )
    actor_line = f"\nActor: {actor}" if actor else ""
    try:
        from inneros_core_runtime import ops_owner_terminal_brief as otb

        brief = otb.terminal_detail_block(task) if status in {"blocked", "failed", "partial"} else ""
    except Exception:
        brief = ""
    blocker_line = (
        f"\n{brief or str(blocker or task.get('blocker') or '')[:400]}"
        if status in {"blocked", "failed"}
        else ""
    )
    ev = evidence or {}
    sha = str(ev.get("commit_sha") or ev.get("sha") or "")[:12]
    branch = str(ev.get("branch") or "")
    extra = ""
    if sha or branch:
        extra = f"\nBranch: {branch or '?'} · SHA: {sha or '?'}"

    fin = ""
    if status == "completed":
        fin = "✅ TAREA TERMINADA\n"
    elif status in {"blocked", "failed"}:
        fin = "⚠️ TAREA BLOQUEADA\n" if status == "blocked" else "❌ TAREA FALLIDA\n"

    body = (
        f"{fin}🧠 RalfIA {icon} OPS {status.upper()}\n"
        f"{_format_task_line(task)}"
        f"{actor_line}{blocker_line}{extra}\n"
        f"{ralfia_time.format_log()}"
    )
    key = _dedupe_key("ops", f"{task.get('task_id')}:{status}:{prev}")
    if not _can_send("ops", key):
        return {"ok": False, "skipped": "cooldown_or_dedupe"}

    ha_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    try:
        from inneros_core_runtime.notifications import ops_ha_owner_auth as ops_ha

        if ops_ha.ha_auth_enabled():
            detail = str(blocker or ev.get("summary") or ev.get("notes") or "")[:200]
            ha_out = ops_ha.notify_companion_ops_outcome(task, status=status, detail=detail)
    except Exception:
        pass

    tg_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    try:
        from inneros_core_runtime.notifications import telegram_client as tg

        if tg.telegram_enabled() and tg.configured():
            tg_out = tg.send_message(body[:4000], parse_mode="Markdown")
    except Exception:
        pass
    result = {"ok": False, "skipped": "whatsapp_disabled"}
    if _whatsapp_enabled():
        result = send_alert_whatsapp(body, prefix_node=False)
        if result.get("ok"):
            _mark_sent("ops", key)
    delivery_parts = []
    if result.get("ok"):
        delivery_parts.append("whatsapp")
    if ha_out.get("ok"):
        delivery_parts.append("ha_companion_ops")
    if tg_out.get("ok"):
        delivery_parts.append("telegram")
        _mark_sent("ops", key)
    inneros_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    try:
        from inneros_core_runtime.notifications import inneros_owner_lifecycle as life

        inneros_out = life.notify_lifecycle(
            task,
            event=status,
            detail=blocker_line.strip() or str(ev.get("summary") or "")[:300],
            previous_status=prev,
        )
        if inneros_out.get("ok"):
            delivery_parts.append("inneros_ntfy")
    except Exception:
        pass

    delivery = "+".join(delivery_parts) if delivery_parts else "unreachable"
    return {
        "ok": bool(result.get("ok") or ha_out.get("ok") or tg_out.get("ok") or inneros_out.get("ok")),
        "result": result,
        "ha_companion": ha_out,
        "telegram": tg_out,
        "inneros_push": inneros_out,
        "task_id": task.get("task_id"),
        "status": status,
        "delivery_mode": delivery,
    }


def notify_dev_swarm_outcome(
    *,
    task_id: str,
    repo: str,
    branch: str,
    outcome: str,
    blocker: str | None = None,
    files_touched: list[str] | None = None,
    commit_head: str | None = None,
) -> dict[str, Any]:
    """Send WhatsApp when a Dev Swarm worker finishes PASS/FAIL."""
    if not NOTIFY_OPS_TASKS:
        return {"ok": False, "skipped": "NOTIFY_OPS_TASKS=0"}

    outcome_u = (outcome or "FAIL").upper()
    icon = "✅" if outcome_u == "PASS" else "⛔"
    files = ", ".join((files_touched or [])[:5])
    files_line = f"\nFiles: {files}" if files else ""
    blocker_line = f"\nBlocker: {str(blocker or '')[:400]}" if outcome_u != "PASS" else ""
    sha_line = f"\nSHA: {commit_head}" if commit_head else ""

    body = (
        f"🧠 RalfIA {icon} Dev Swarm {outcome_u}\n"
        f"Ops: {task_id}\n"
        f"Repo: {repo}\n"
        f"Branch: {branch}{sha_line}{files_line}{blocker_line}\n"
        f"{ralfia_time.format_log()}"
    )
    key = _dedupe_key("swarm", f"{task_id}:{outcome_u}:{branch}")
    if not _can_send("swarm", key):
        return {"ok": False, "skipped": "cooldown_or_dedupe"}

    ha_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    try:
        from inneros_core_runtime.notifications import ops_ha_owner_auth as ops_ha

        if ops_ha.ha_auth_enabled():
            ha_out = ops_ha.notify_companion_scout_alert(
                title=f"Dev Swarm {outcome_u}",
                message=body[:3500],
            )
    except Exception:
        pass
    tg_out: dict[str, Any] = {"ok": False, "skipped": "not_attempted"}
    try:
        from inneros_core_runtime.notifications import telegram_client as tg

        if tg.telegram_enabled() and tg.configured():
            tg_out = tg.send_message(body[:4000], parse_mode="Markdown")
    except Exception:
        pass
    result = {"ok": False, "skipped": "whatsapp_disabled"}
    if _whatsapp_enabled():
        result = send_alert_whatsapp(body, prefix_node=False)
        if result.get("ok"):
            _mark_sent("swarm", key)
    ok = bool(result.get("ok") or ha_out.get("ok") or tg_out.get("ok"))
    if ok:
        _mark_sent("swarm", key)
    modes = []
    if ha_out.get("ok"):
        modes.append("ha_companion_ops")
    if tg_out.get("ok"):
        modes.append("telegram")
    if result.get("ok"):
        modes.append("whatsapp")
    return {
        "ok": ok,
        "result": result,
        "ha_companion": ha_out,
        "telegram": tg_out,
        "task_id": task_id,
        "outcome": outcome_u,
        "delivery_mode": "+".join(modes) if modes else "unreachable",
    }


def resend_ops_owner_authorization(task_id: str) -> dict[str, Any]:
    """Force-resend exactly one existing ops authorization card by task_id."""
    tid = str(task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    from raphiia_openai import mongo_store
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL

    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "task_not_found", "task_id": tid}
    status = str(task.get("status") or "").lower()
    if status in TERMINAL_OPS:
        return {"ok": False, "error": "task_terminal", "task_id": tid, "status": status}
    return notify_ops_owner_authorization_request(task, force=True)


def notify_claim_failures_exhausted(
    task: dict[str, Any] | None, *, failures: int = 0, reason: str = ""
) -> dict[str, Any]:
    """Best-effort owner alert: task tripped to human review after N claim failures.

    Never raises; plain text (no Markdown) so failure reasons cannot break
    formatting. Called once per trip (tripped tasks are unclaimable, so no
    repeat releases can re-fire it).
    """
    try:
        from inneros_core_runtime.notifications import telegram_client as tg

        if not (tg.telegram_enabled() and tg.configured()):
            return {"ok": False, "skipped": "telegram_unavailable"}
        tid = str((task or {}).get("task_id") or "?")
        text = (
            f"Claim guard: {tid} claim fallo {failures}x seguidos ({reason}). "
            "Paso a pending_human_review. Revisa worktree/lane antes de reintentar."
        )
        return tg.send_message(text, parse_mode="")
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}
