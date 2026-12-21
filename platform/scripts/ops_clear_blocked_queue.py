#!/usr/bin/env python3
"""Supersede every blocked OPS task (owner requested empty blocked queue)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    dry = not args.apply

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    col = db[OPS_TASKS_COL]
    rows = list(col.find({"status": "blocked"}, {"_id": 0, "task_id": 1, "title": 1}))
    for task in rows:
        tid = str(task.get("task_id") or "")
        if not tid or dry:
            continue
        col.update_one(
            {"task_id": tid},
            {
                "$set": {
                    "status": "superseded",
                    "superseded_at": _now(),
                    "superseded_by": "ops_clear_blocked_queue",
                    "superseded_reason": "owner_clear_blocked_queue_20261129",
                    "do_not_auto_dispatch": True,
                    "updated_at": _now(),
                },
                "$inc": {"revision": 1},
            },
        )
    out = {"ok": True, "dry_run": dry, "count": len(rows), "task_ids": [r.get("task_id") for r in rows]}
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())