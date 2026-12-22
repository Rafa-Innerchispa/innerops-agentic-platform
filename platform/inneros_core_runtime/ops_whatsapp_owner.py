"""WhatsApp owner: SI ops_xxx / NO ops_xxx — autorización clara para ops tasks."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

AUTH_RE = re.compile(
    r"^(?:SI|SÍ|AUTORIZO|OK|CONFIRMAR)\s+(?:ops[_\s-]*)?([a-f0-9]{6,12})\s*$",
    re.I,
)
DENY_RE = re.compile(
    r"^(?:NO|RECHAZO|CANCELAR)\s+(?:ops[_\s-]*)?([a-f0-9]{6,12})\s*$",
    re.I,
)
BUTTON_AUTH_RE = re.compile(r"^ops\.auth\.(yes|no)\.(ops_[a-f0-9]{12})$", re.I)
NUMERIC_AUTH_RE = re.compile(r"^[12]$")


def _resolve_task_id(fragment: str) -> str | None:
    frag = (fragment or "").strip().lower()
    if frag.startswith("ops_"):
        return frag
    from raphiia_openai import mongo_store
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.human_task_id import find_tasks_by_human_task_id, normalize_human_task_id

    alias_hits = find_tasks_by_human_task_id(fragment.upper(), limit=3)
    if len(alias_hits) == 1:
        return str(alias_hits[0]["task_id"])
    if len(alias_hits) > 1:
        active = [t for t in alias_hits if str(t.get("status") or "").lower() not in {"completed", "cancelled", "superseded"}]
        if len(active) == 1:
            return str(active[0]["task_id"])

    db = mongo_store.get_db()
    alias = normalize_human_task_id(fragment)
    alias_row = db[OPS_TASKS_COL].find_one({"human_task_id": alias}, {"task_id": 1}, sort=[("updated_at", -1)])
    if alias_row and alias_row.get("task_id"):
        return str(alias_row["task_id"])
    exact = f"ops_{frag}" if not frag.startswith("ops_") else frag
    if db[OPS_TASKS_COL].find_one({"task_id": exact}, {"task_id": 1}):
        return exact
    matches = list(
        db[OPS_TASKS_COL]
        .find({"task_id": {"$regex": f"{re.escape(frag)}$"}}, {"task_id": 1})
        .sort("updated_at", -1)
        .limit(5)
    )
    if len(matches) == 1:
        return str(matches[0]["task_id"])
    return None


def _git_head(path: str) -> str:
    proc = subprocess.run(
        ["git", "-C", path, "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "rev-parse failed")
    return proc.stdout.strip()


def _maybe_auto_complete_verification(provider: str, task: dict[str, Any], claim: dict[str, Any]) -> dict[str, Any] | None:
    """Canary solo lectura: cierra con commit_sha del worktree (0 créditos LLM)."""
    objective = str(task.get("objective") or "").lower()
    if str(task.get("task_class") or "") != "verification" or "rev-parse" not in objective:
        return None
    wt = str(claim.get("worktree") or "").strip()
    if not wt:
        return None
    from inneros_core_runtime import interactive_ops_runner as ior

    sha = _git_head(wt)
    tok = str(claim.get("claim_token") or "")
    tid = str(task.get("task_id") or "")
    return ior.complete_ops_task(
        provider,
        tid,
        claim_token=tok,
        status="completed",
        evidence={"commit_sha": sha, "notes": "whatsapp SI → auto complete verification canary"},
    )




def _format_claim_failure(tid: str, provider: str, out: dict, claim: dict) -> str:
    err = str(out.get("error") or claim.get("error") or "unknown")
    details = claim.get("details") or {}
    inner = details.get("error") if isinstance(details, dict) else None
    if err == "worktree_required":
        detail = inner or details
        hint = ""
        if isinstance(details, dict) and details.get("error") == "remote_base_ref_missing":
            hint = " El repo puede usar *master* en lugar de main; acabo de aplicar fallback en Intel."
        return (
            f"❌ Claim `{tid}` ({provider}): no se pudo crear *worktree* (Git). "
            f"Si escuchaste worktree required, es este error.{hint} "
            f"Detalle: {detail}. Reintenta Confirmar en 30s."
        )
    return f"❌ No pude autorizar/claim `{tid}` ({provider}): {err}"


def handle_owner_reply(
    message: str,
    *,
    owner_actor: str = "RAFAEL",
    phone: str | None = None,
    channel: str = "whatsapp",
) -> dict[str, Any] | None:
    text = (message or "").strip()
    btn = BUTTON_AUTH_RE.match(text)
    if btn:
        text = f"{'SI' if btn.group(1).lower() == 'yes' else 'NO'} {btn.group(2)}"
    if NUMERIC_AUTH_RE.match(text) and phone:
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

        pending_rows = ops_pending.pending_for_phone(phone, limit=2)
        if len(pending_rows) == 1:
            tid = str(pending_rows[0].get("task_id") or "")
            text = f"{'SI' if text == '1' else 'NO'} {tid}"
        elif len(pending_rows) > 1:
            return {
                "ok": False,
                "text": "Hay varias autorizaciones pendientes. Usa el botón de la tarea exacta.",
                "action": "ambiguous_numeric_auth",
            }
    deny = DENY_RE.match(text)
    if deny:
        tid = _resolve_task_id(deny.group(1)) or deny.group(1)
        from raphiia_openai import mongo_store
        from inneros_core_runtime.coordination_live import OPS_TASKS_COL
        from inneros_core_runtime import cursor_ops_runner as cor
        from inneros_core_runtime import durable_coordination_spine
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

        db = mongo_store.get_db()
        task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
        if not task:
            return {"ok": False, "text": f"No encontré la tarea {tid}.", "task_id": tid, "action": "deny"}
        status_before = str(task.get("status") or "").lower()
        if status_before in cor.CANCEL_TERMINAL_STATUSES:
            return {
                "ok": False,
                "text": f"⚠️ {tid} ya está {status_before}; no ejecuté otra cancelación.",
                "task_id": tid,
                "action": "deny_closed",
            }
        out = durable_coordination_spine.signal_task_workflow(tid, "cancel", f"owner_rejected_{channel}")
        if out.get("ok"):
            cancelled = cor.cancel_ops_task(
                tid, owner_actor=owner_actor, reason="owner_cancel", channel=channel, known_task=task,
            )
            if cancelled.get("ok"):
                ops_pending.mark_cancel_requested(tid)
        task_after = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
        status_after = str(task_after.get("status") or "").lower()
        if status_after in {"cancelled", "canceled", "superseded"}:
            ops_pending.clear_pending(tid)
            body = f"❌ Acción cancelada · {tid}"
            action = "deny"
        elif out.get("ok"):
            body = f"⏳ Cancelación solicitada · {tid} · esperando confirmación del workflow"
            action = "deny_pending"
        else:
            body = f"❌ No pude solicitar cancelación · {tid}"
            action = "deny_failed"
        return {
            "ok": bool(out.get("ok")),
            "text": body,
            "task_id": tid,
            "action": action,
            "status": status_after,
        }

    if re.fullmatch(r"^(?:s[ií]|dale|ok|autorizo|autoriza)\.?$", text, re.I) and phone:
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

        pending = ops_pending.latest_pending(phone)
        if pending:
            tid = str(pending.get("task_id") or "")
            text = f"SI {tid}"
            auth = AUTH_RE.match(text)
        else:
            auth = None
    elif re.fullmatch(r"^(?:no|rechazo|cancelar)\.?$", text, re.I) and phone:
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

        pending = ops_pending.latest_pending(phone)
        if pending:
            tid = str(pending.get("task_id") or "")
            return handle_owner_reply(f"NO {tid}", owner_actor=owner_actor, phone=phone, channel=channel)
    else:
        auth = AUTH_RE.match(text)
    if not auth:
        if re.fullmatch(r"^(?:SI|SÍ|OK)$", text, re.I):
            from raphiia_openai import mongo_store
            from inneros_core_runtime.coordination_live import OPS_TASKS_COL

            pending = list(
                mongo_store.get_db()[OPS_TASKS_COL]
                .find(
                    {
                        "status": {
                            "$regex": "^awaiting_",
                        },
                        "owner_authorized_at": {"$exists": False},
                    },
                    {"task_id": 1},
                )
                .sort("updated_at", -1)
                .limit(2)
            )
            if len(pending) == 1:
                tid = str(pending[0]["task_id"])
                text = f"SI {tid}"
                auth = AUTH_RE.match(text)
        if not auth:
            return None

    tid = _resolve_task_id(auth.group(1)) or auth.group(1)
    from raphiia_openai import mongo_store
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime import execution_binding as eb
    from inneros_core_runtime import interactive_ops_runner as ior
    from inneros_core_runtime import ops_owner_decision_registry as decisions
    from inneros_core_runtime.interactive_ops_orchestrator import owner_order_execute

    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
    if not task:
        return {"ok": False, "text": f"No encontré la tarea {tid}.", "task_id": tid, "action": "auth"}

    terminal = {"completed", "failed", "blocked", "partial", "cancelled", "canceled", "superseded"}
    status_now = str(task.get("status") or "").lower()
    if task.get("cancellation_requested_at"):
        return {
            "ok": False,
            "text": f"⚠️ {tid} tiene cancelación solicitada; no se puede autorizar mientras se reconcilia.",
            "task_id": tid,
            "action": "auth_cancel_pending",
        }
    if status_now in terminal:
        return {
            "ok": False,
            "text": (
                f"⚠️ `{tid}` ya está *{status_now}* (acción cerrada).\n"
                "No se puede confirmar de nuevo: pide una tarea nueva desde el canary/ops."
            ),
            "task_id": tid,
            "action": "auth_closed",
        }

    decision_row = decisions.publish_decision_request(task)
    nonce = str(decision_row.get("nonce") or "")
    if not decision_row.get("ok") or not nonce:
        return {
            "ok": False,
            "text": f"⚠️ `{tid}` ya fue resuelta por otro canal.",
            "task_id": tid,
            "action": "auth_late_duplicate",
        }
    consumed = decisions.consume_decision(
        task_id=tid, nonce=nonce, decision="approve", channel="telegram", owner_actor=owner_actor,
    )
    if not consumed.get("ok"):
        decided_by = str(consumed.get("decided_by") or "otro canal")
        return {
            "ok": False,
            "text": f"⚠️ `{tid}` ya fue *Autorizada por {decided_by}*. Esta respuesta queda rechazada.",
            "task_id": tid,
            "action": "auth_late_duplicate",
        }

    from inneros_core_runtime import ops_durable_review_loop as odrl

    resume = odrl.owner_approve_resume_same_task(
        tid, owner_actor=owner_actor, nonce=nonce, channel="telegram",
    )
    if resume.get("ok"):
        return {
            "ok": True,
            "text": f"✅ `{tid}` · reintento autorizado en la *misma* tarea (sin duplicar OPS).",
            "task_id": tid,
            "action": "durable_review_retry",
            "temporal": resume.get("temporal"),
        }

    provider = eb.normalize_provider(task.get("preferred_provider") or task.get("assignee"))
    binding = eb.resolve_execution_binding(task)
    if not eb.requires_external_owner_authorization(task, binding):
        if provider in {"dev_swarm", "dev-swarm"}:
            ior.authorize_ops_task(provider, tid, owner_actor=owner_actor, channel="whatsapp")
        else:
            from datetime import datetime, timezone

            mongo_store.get_db()[OPS_TASKS_COL].update_one(
                {"task_id": tid},
                {
                    "$set": {
                        "owner_authorized_at": datetime.now(timezone.utc).isoformat(),
                        "owner_authorized_by": owner_actor,
                        "owner_authorization_channel": "whatsapp",
                    }
                },
            )
        try:
            from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

            ops_pending.clear_pending(tid)
        except Exception:
            pass
        try:
            from inneros_core_runtime import competition_lane_dispatch as cld

            spawn = cld.spawn_competition_execute(tid)
        except Exception as exc:
            spawn = {"ok": False, "error": str(exc)[:120]}
        extra = " Alexa en curso." if spawn.get("ok") else ""
        return {
            "ok": True,
            "text": f"✅ {tid} · carril interno.{extra}",
            "task_id": tid,
            "action": "auth_internal_no_gate",
            "competition_spawn": spawn,
        }

    out = owner_order_execute(
        provider,
        task_id=tid,
        owner_actor=owner_actor,
        channel="telegram",
        owner_approved=True,
    )
    claim = out.get("claim") or {}
    attempts = 0
    while not out.get("ok") and str((out.get("claim") or {}).get("error") or "") == "worktree_required" and attempts < 3:
        attempts += 1
        import time
        time.sleep(min(2 ** attempts, 8))
        out = owner_order_execute(provider, task_id=tid, owner_actor=owner_actor, channel="telegram", owner_approved=True)
    claim = out.get("claim") or {}
    if not out.get("ok"):
        return {
            "ok": False,
            "text": f"❌ No pude autorizar/claim {tid} ({provider}): {out.get('error') or claim.get('error')}",
            "task_id": tid,
            "action": "auth",
            "details": out,
        }

    # WhatsApp: confirmar la acción del owner; no auto-cerrar canary (evita failed inmediato en Temporal).
    auto = None
    comp_spawn = None
    if provider in {"codex", "antigravity", "gemini"}:
        try:
            from inneros_core_runtime import competition_lane_dispatch as cld

            task_now = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}) or task
            comp_spawn = cld.maybe_spawn_after_claim(task_now)
        except Exception:
            comp_spawn = None

    lines = [
        f"✅ Acción confirmada · {provider.upper()} · `{tid}`",
        f"Modelo: {claim.get('pinned_model') or 'env'}",
        f"Estado: {str(claim.get('execution_binding', {}).get('status') or task.get('status') or 'en curso')}",
    ]
    if claim.get("worktree"):
        lines.append(f"Worktree: …{str(claim.get('worktree'))[-48:]}")
    finish = None
    if tid:
        try:
            from inneros_core_runtime.ops_verification_autofinish import try_finish_verification_task

            finish = try_finish_verification_task(task_id=tid, provider=provider, owner_actor=owner_actor)
        except Exception:
            finish = None
    if finish and finish.get("ok"):
        lines.append(f"Cierre automático canary · SHA `{finish.get('commit_sha', '')[:12]}`")
    elif provider in {"cursor", "codex", "antigravity", "gemini"}:
        lines.append("La tarea quedó en carril IDE; el autofinish intentará cerrar canaries read-only.")
    try:
        from inneros_core_runtime import whatsapp_ops_auth_pending as ops_pending

        ops_pending.clear_pending(tid)
    except Exception:
        pass
    try:
        from inneros_core_runtime.notifications.ops_task_alerts import notify_ops_transition

        task2 = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
        notify_ops_transition(task2, previous_status=str(task.get("status") or ""), actor=owner_actor)
    except Exception:
        pass
    return {
        "ok": True,
        "text": "\n".join(lines),
        "task_id": tid,
        "action": "auth",
        "claim": claim,
        "auto_complete": auto,
    }
