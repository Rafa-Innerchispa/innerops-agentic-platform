#!/usr/bin/env python3
"""Live probe: durable review lane (read-only + optional dry-run authorize path check)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_durable_review_loop as odrl
from raphiia_openai import mongo_store


def _list_changes_required(limit: int = 15) -> list[dict]:
    col = mongo_store.get_db()[OPS_TASKS_COL]
    cur = col.find(
        {"status": "changes_required"},
        {"_id": 0, "task_id": 1, "human_task_id": 1, "title": 1, "revision": 1, "review_recoverable": 1},
    ).sort("updated_at", -1).limit(limit)
    return list(cur)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-id", default="", help="Specific ops_… to preflight")
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args()

    out: dict = {"changes_required": _list_changes_required(args.limit), "probes": []}
    targets = [args.task_id] if args.task_id else [r["task_id"] for r in out["changes_required"][:3]]
    for tid in targets:
        if not tid:
            continue
        pf = odrl.preflight_before_mutation(tid, actor="ops_durable_review_live_probe")
        out["probes"].append({"task_id": tid, "preflight": pf})
    out["workflow_signal"] = {
        "review_retry_authorized": hasattr(
            __import__("inneros_core_runtime.temporal_workflows", fromlist=["OpsTaskWorkflow"]).OpsTaskWorkflow,
            "review_retry_authorized",
        )
    }
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())