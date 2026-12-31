#!/usr/bin/env python3
"""HA certification canary: create → synthetic auth → claim → terminal (cursor, intel)."""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

RUNTIME = Path(os.environ.get("INNEROS_PLATFORM_RUNTIME", "/home/rlopez/inneros/inneros_core/platform"))
sys.path.insert(0, str(RUNTIME))

TERMINAL = frozenset({"completed", "failed", "blocked", "cancelled", "superseded", "partial"})


def main() -> int:
    os.environ.setdefault("INNEROS_NODE_ROLE", "intel")
    os.environ["INNEROS_OPS_SYNTHETIC_CANARY_AUTH"] = "1"
    os.environ["NOTIFY_OPS_PRIMARY"] = "inneros_push"
    from inneros_core_runtime import coordination_live as cl
    from inneros_core_runtime import interactive_ops_orchestrator as ioo
    from inneros_core_runtime import ops_peer_degradation as opd
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    corr = f"HA-CERT-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
    created = cl.create_ops_task(
        assignee="antigravity",
        title=f"[HA CERT] Coordinación terminal sin créditos · {corr}",
        objective=(
            f"Canario certificación Antigravity bounded: marker docs/ANTIGRAVITY_CANARY.md. {corr}"
        ),
        correlation_id=corr,
        from_agent="ops_ha_certification",
        repo="Rafa-Innerchispa/innerops-agentic-platform",
        preferred_provider="antigravity",
        execution_lane="canary",
        do_not_auto_dispatch=True,
        task_class="canary",
        payload={
            "provider_canary": "antigravity",
            "synthetic_canary": True,
            "synthetic_canary_issuer": "inneros_ops_provider_bounded_canary",
            "execution_mode": "SYNTHETIC_CANARY",
            "owner_execution_node": "intel",
            "interaction_mode": "autonomous",
            "headless_spawn_suppressed": True,
            "fleet_canary_direct_bounded": True,
            "verify_tests": "platform/tests/test_provider_ops_canary_receipt.py",
        },
    )
    tid = str(created.get("task_id") or "")
    report = {
        "correlation_id": corr,
        "create": created,
        "cluster": opd.degradation_snapshot(),
    }
    if not tid:
        report["certified"] = False
        print(json.dumps(report, indent=2, default=str))
        return 1

    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "owner_authorized_at": datetime.now(timezone.utc).isoformat(),
                "owner_authorization_channel": "synthetic_canary",
                "owner_approved": True,
                "owner_authorized_by": "SYSTEM_HA_CERT",
            }
        },
    )
    exec_out = ioo.owner_order_execute("antigravity", task_id=tid, owner_actor="SYSTEM_HA_CERT", channel="ha_certification")
    report["owner_execute"] = exec_out
    if exec_out.get("ok") and exec_out.get("stage") == "claimed":
        from inneros_core_runtime import interactive_provider_bounded_executor as ipb

        report["bounded"] = ipb.execute_claimed_task(tid, "antigravity")
    task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
    st = str(task.get("status") or "")
    report["terminal_status"] = st
    for _ in range(24):
        if st in {"completed", "failed", "blocked", "superseded"}:
            break
        import time

        time.sleep(5)
        task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
        st = str(task.get("status") or "")
    report["certified"] = st == "completed"
    report["generated_at"] = datetime.now(timezone.utc).isoformat()

    ev = RUNTIME.parent / "var" / "evidence" / "ops_ha_certification_canary.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["certified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())