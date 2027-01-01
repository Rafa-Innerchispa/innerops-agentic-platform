"""Notificaciones ntfy de ciclo de vida OPS (inicio, fallo, terminada, atascada)."""

from __future__ import annotations

import os
from typing import Any

from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy
from inneros_core_runtime.notifications import inneros_owner_message as msgfmt
from inneros_core_runtime.owner_push_tokens import public_base_url

LIFECYCLE_ON = lambda: os.getenv("NOTIFY_OPS_INNEROS_LIFECYCLE", "1").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

EVENT_LABELS = {
    "authorized": ("Autorizada", "high", ["white_check_mark"]),
    "authorized_pending_claim": ("Autorizada — esperando IDE", "default", ["hourglass"]),
    "authorized_pending_peer": ("Autorizada — otro servidor", "default", ["hourglass"]),
    "claimed": ("Tarea en curso", "default", ["arrow_forward"]),
    "in_progress": ("Ejecutando", "default", ["hourglass_flowing_sand"]),
    "completed": ("Terminada", "default", ["white_check_mark"]),
    "failed": ("Falló", "high", ["x"]),
    "failed_pipeline": ("Falló (pipeline)", "high", ["wrench"]),
    "blocked": ("Bloqueada", "high", ["no_entry"]),
    "blocked_owner_action": ("Pendiente de ti", "max", ["raising_hand"]),
    "run_stopped": ("Se detuvo - decide tú", "high", ["raising_hand"]),
    "cancelled": ("Cancelada", "low", ["no_entry_sign"]),
    "stalled": ("Atascada / sin avance", "high", ["warning"]),
    "verification": ("En verificación", "default", ["mag"]),
}


def _click(task_id: str) -> str:
    return f"{public_base_url()}/owner-ops/?task_id={task_id}"


def _matrix_synthetic_lifecycle_muted(task: dict[str, Any]) -> bool:
    """Matrix40 / synthetic canaries must not flood owner ntfy or Alexa."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("matrix_probe") or payload.get("synthetic_canary"):
        return os.getenv("NOTIFY_OPS_LIFECYCLE_MATRIX", "0").strip().lower() not in {
            "1",
            "true",
            "yes",
            "on",
        }
    if str(task.get("task_class") or "").lower() == "canary":
        title = str(task.get("title") or "")
        if "matrix40r" in title.lower() or "synthetic canary" in title.lower():
            return os.getenv("NOTIFY_OPS_LIFECYCLE_MATRIX", "0").strip().lower() not in {
                "1",
                "true",
                "yes",
                "on",
            }
    return False


def _email_lifecycle_noise(task: dict[str, Any]) -> bool:
    """Correo AG-* no debe inundar el mismo topic que autorizaciones creative/IDE."""
    title = str(task.get("title") or "")
    corr = str(task.get("correlation_id") or "").lower()
    lane = str(task.get("execution_lane") or "").lower()
    is_email = title.startswith("[Correo/") or corr.startswith("email:") or lane == "email_intelligence"
    if not is_email:
        return False
    return os.getenv("NOTIFY_OPS_LIFECYCLE_EMAIL", "0").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }


def _dedupe_seen(task_id: str, event: str) -> bool:
    if not task_id:
        return False
    from raphiia_openai import mongo_store

    col = mongo_store.get_db()["ralfia_owner_push_dedupe"]
    key = f"{task_id}:{event}"
    return col.find_one({"_id": key}) is not None


def _dedupe_mark_sent(
    task_id: str,
    event: str,
    *,
    ntfy_id: str = "",
    publish_ok: bool = False,
) -> None:
    if not task_id or not publish_ok:
        return
    from raphiia_openai import mongo_store

    col = mongo_store.get_db()["ralfia_owner_push_dedupe"]
    key = f"{task_id}:{event}"
    if col.find_one({"_id": key}):
        return
    col.insert_one(
        {
            "_id": key,
            "task_id": task_id,
            "event": event,
            "ntfy_id": ntfy_id or None,
            "created_at": __import__("time").time(),
        }
    )


def notify_lifecycle(
    task: dict[str, Any],
    *,
    event: str,
    detail: str = "",
    previous_status: str = "",
    force: bool = False,
) -> dict[str, Any]:
    if not LIFECYCLE_ON() or not ntfy.configured():
        return {"ok": False, "skipped": "inneros_lifecycle_off"}
    if _matrix_synthetic_lifecycle_muted(task):
        return {"ok": False, "skipped": "matrix_synthetic_lifecycle_muted", "task_id": str(task.get("task_id") or "")}
    if _email_lifecycle_noise(task):
        return {"ok": False, "skipped": "email_lifecycle_muted", "task_id": str(task.get("task_id") or "")}
    ev = (event or "").strip().lower() or str(task.get("status") or "update").lower()
    tid = str(task.get("task_id") or "")
    if not force and _dedupe_seen(tid, ev):
        return {"ok": False, "skipped": "duplicate_lifecycle", "task_id": tid, "event": ev}
    label, priority, tags = EVENT_LABELS.get(ev, ("OPS", "default", ["bell"]))
    alias = msgfmt.task_code(task)
    provider = str(task.get("assignee") or task.get("preferred_provider") or "?").upper()
    if previous_status:
        detail = (detail + f"\nTransición: {previous_status} → {task.get('status', ev)}").strip()
    title, msg = msgfmt.format_owner_push(task, event=ev, detail=detail)
    try:
        from inneros_core_runtime import owner_push_history as inbox

        if tid:
            inbox.record_lifecycle(
                task_id=tid,
                human_task_id=alias,
                provider=provider,
                event=ev,
                title=title,
                message=msg,
            )
    except Exception:
        pass
    out = ntfy.publish(
        msg[:3800],
        title=title,
        tags=tags,
        priority=priority,
        click=_click(tid) if tid else "",
        extras={"task_id": tid, "event": ev, "channel": "inneros_lifecycle"},
    )
    require_id = os.getenv("NTFY_REQUIRE_PUBLISH_ID", "1").strip().lower() in {"1", "true", "yes"}
    publish_ok = bool(out.get("ok")) and (bool(out.get("id")) or not require_id)
    if not publish_ok:
        try:
            from inneros_core_runtime.notifications import telegram_client as tg

            if tg.telegram_enabled() and tg.configured():
                tg_out = tg.send_message(f"{title}\n{msg}"[:3900])
                out["telegram_fallback"] = tg_out
                if tg_out.get("ok"):
                    publish_ok = True
        except Exception as exc:
            out["telegram_fallback_error"] = type(exc).__name__
    if publish_ok:
        _dedupe_mark_sent(tid, ev, ntfy_id=str(out.get("id") or ""), publish_ok=True)
    elif force and not require_id and out.get("ok"):
        _dedupe_mark_sent(tid, ev, ntfy_id=str(out.get("id") or ""), publish_ok=True)
    out["publish_ok"] = publish_ok
    out["dedupe_committed"] = publish_ok
    if publish_ok or force:
        try:
            from inneros_core_runtime.notifications import ops_alexa_announce as alexa

            ax = alexa.mirror_lifecycle_to_alexa(task, event=ev, detail=detail, force=force)
            out["alexa_announce"] = ax
        except Exception as exc:
            out["alexa_announce"] = {"ok": False, "error": type(exc).__name__}
    return out