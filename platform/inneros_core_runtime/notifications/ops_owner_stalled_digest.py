"""Resumen periódico al owner: aprobadas que no terminaron (evita depender de memoria)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy
from inneros_core_runtime.notifications import inneros_owner_lifecycle as life
from raphiia_openai import mongo_store

_TERMINAL = frozenset({"completed", "done", "cancelled", "superseded", "archived"})


def _stuck_rows(*, hours: int = 24, limit: int = 12) -> list[dict[str, Any]]:
    db = mongo_store.get_db()
    cut = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    return list(
        db[OPS_TASKS_COL]
        .find(
            {
                "owner_authorized_at": {"$gte": cut},
                "status": {"$nin": list(_TERMINAL)},
                "assignee": {"$in": ["antigravity", "codex", "cursor", "chatgpt", "meta", "qwen_coding"]},
                "title": {"$not": {"$regex": r"^\[Correo/", "$options": "i"}},
            },
            {"_id": 0, "task_id": 1, "status": 1, "title": 1, "owner_outcome_class": 1, "blocker": 1},
        )
        .sort("updated_at", -1)
        .limit(limit)
    )


def publish_stalled_digest(*, force: bool = False) -> dict[str, Any]:
    rows = _stuck_rows()
    if not rows:
        return {"ok": True, "skipped": "no_stuck_ops", "count": 0}
    lines = [
        "RESUMEN OPS — aprobadas sin cerrar (no es spam de correo).",
        f"Tareas: {len(rows)}",
        "",
    ]
    for r in rows:
        tid = r.get("task_id")
        lines.append(f"• {tid} · {r.get('status')} · {(r.get('title') or '')[:55]}")
        if r.get("blocker"):
            lines.append(f"  → {(str(r.get('blocker'))[:120])}")
    lines.append("")
    lines.append("Abre InnerOS Push topic ralfia-owner-ops en 192.168.1.4:2586 (misma Wi‑Fi/VPN).")
    msg = "\n".join(lines)
    if not ntfy.configured():
        return {"ok": False, "error": "ntfy_not_configured", "count": len(rows)}
    tid = "ops_owner_stalled_digest"
    ev = "stalled_digest"
    if not force and life._dedupe_seen(tid, ev):  # noqa: SLF001
        return {"ok": False, "skipped": "digest_dedupe", "count": len(rows)}
    out = ntfy.publish(msg, title="InnerOS · cola sin cerrar", priority="max", tags=["warning", "clipboard"])
    if out.get("ok") and out.get("id"):
        life._dedupe_mark_sent(tid, ev, ntfy_id=str(out["id"]), publish_ok=True)  # noqa: SLF001
    return {**out, "count": len(rows), "tasks": [r.get("task_id") for r in rows]}