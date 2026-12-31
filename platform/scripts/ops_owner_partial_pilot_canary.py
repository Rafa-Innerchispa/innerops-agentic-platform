#!/usr/bin/env python3
"""Real OPS (no synthetic suppress): owner Push for phased-delivery pilot observability."""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

RUNTIME = Path(os.environ.get("INNEROS_PLATFORM_RUNTIME", "/home/rlopez/inneros/inneros_core/platform"))
sys.path.insert(0, str(RUNTIME))
os.environ.setdefault("NOTIFY_OPS_PRIMARY", "inneros_push")


def main() -> int:
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import ops_owner_approval_ha as oah
    from raphiia_openai import mongo_store
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL

    corr = f"OWNER-PARTIAL-PILOT-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    created = cl.create_ops_task(
        assignee="antigravity",
        title=f"[piloto partial] Entrega por fases — observación owner · {corr}",
        objective=(
            "Piloto de entrega parcial (solo lectura/observación): "
            "ver en owner-ops que phased_delivery conserva código si falta media. "
            "No ejecutar gasto de modelo hasta tu aprobación en InnerOS Push."
        ),
        correlation_id=corr,
        from_agent="cursor_owner_partial_pilot",
        repo="Rafa-Innerchispa/innerops-agentic-platform",
        preferred_provider="antigravity",
        execution_lane="antigravity_interactive",
        task_class="verification",
        payload={
            "delivery_phases": ["code", "verify", "media"],
            "owner_partial_pilot": True,
            "do_not_auto_dispatch": True,
        },
        idempotency_key=corr,
    )
    tid = str(created.get("task_id") or "")
    if not tid:
        print(json.dumps({"ok": False, "stage": "create", "detail": created}, default=str))
        return 1
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {"$set": {"do_not_auto_dispatch": True, "status": "awaiting_owner_authorization"}},
    )
    push = oah.push_owner_approval_ha(
        tid,
        actor="cursor",
        notes="Piloto partial: aprueba solo si quieres que Antigravity ejecute; si no, ignora.",
    )
    report = {
        "ok": bool(push.get("ok")),
        "task_id": tid,
        "correlation_id": corr,
        "create": created,
        "owner_push": push,
        "owner_ops_hint": f"/owner-ops?task_id={tid}",
    }
    out = RUNTIME.parent / "var" / "evidence" / f"ops_owner_partial_pilot_{corr}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({**report, "path": str(out)}, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())