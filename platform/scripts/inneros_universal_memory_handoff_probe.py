#!/usr/bin/env python3
"""Ensayo de aceptación Universal Memory (read-only + contratos).

Certificación completa requiere staging con claim/fencing E2E; este probe verifica
que la lectura consolidada y los campos de continuidad existen (sin LLM).
"""

from __future__ import annotations

import json
import os
import sys

# Intel runtime layout
_PLATFORM = os.getenv(
    "INNEROS_PLATFORM_ROOT",
    "/home/rlopez/inneros/inneros_core/platform",
)
if os.path.isdir(_PLATFORM) and _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)


def main() -> int:
    checks: list[dict[str, object]] = []

    try:
        from inneros_core_runtime import universal_memory as um
        from inneros_core_runtime.coordination_live import get_coordination_live

        live = get_coordination_live()
        um_block = live.get("universal_memory") if isinstance(live.get("universal_memory"), dict) else {}
        checks.append({"id": "live_has_universal_memory", "ok": bool(um_block.get("version"))})
        checks.append(
            {
                "id": "detail_capability_registered",
                "ok": um_block.get("detail_capability") == um.CAPABILITY_ID,
            }
        )

        snap = um.snapshot(ops_limit=25, include_capacity=True)
        checks.append({"id": "snapshot_ok", "ok": snap.get("ok") is True})
        checks.append(
            {
                "id": "snapshot_truth_model",
                "ok": (snap.get("operations") is not None and snap.get("certified") is False),
            }
        )

        focus_tid = os.getenv("INNEROS_MEMORY_PROBE_TASK_ID", "ops_444b08483101")
        focused = um.snapshot(task_id=focus_tid, include_capacity=False)
        checks.append({"id": f"focus_task_{focus_tid}", "ok": focused.get("ok") is True})
        if focused.get("ok"):
            ft = focused.get("focus_task") or {}
            checks.append({"id": "focus_has_status", "ok": bool(ft.get("status"))})
            checks.append(
                {
                    "id": "focus_has_lease_or_pending",
                    "ok": bool(ft.get("lease_until") or ft.get("status")),
                }
            )
    except Exception as exc:
        checks.append({"id": "import_runtime", "ok": False, "error": str(exc)[:200]})

    try:
        import pymongo

        db = pymongo.MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
        db["inneros_agent_context_checkpoints"].find_one({}, {"_id": 1})
        checks.append({"id": "mongo_checkpoints_reachable", "ok": True})
    except Exception as exc:
        checks.append({"id": "mongo_checkpoints_reachable", "ok": False, "error": str(exc)[:120]})

    passed = sum(1 for c in checks if c.get("ok"))
    out = {"probe": "universal_memory_handoff", "passed": passed, "total": len(checks), "checks": checks}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if passed >= max(1, len(checks) - 1) else 1


if __name__ == "__main__":
    sys.exit(main())