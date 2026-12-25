#!/usr/bin/env python3
"""Terminal hygiene: minimal-paid / cert canaries stuck in blocked/awaiting_* (read-only reconcile)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STALE_STATUSES = frozenset(
    {
        "blocked",
        "awaiting_codex_claim",
        "awaiting_cursor_claim",
        "awaiting_antigravity_claim",
        "in_progress",
    }
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    q = {
        "status": {"$in": list(STALE_STATUSES)},
        "$or": [
            {"from_agent": "ops_minimal_paid_canary"},
            {"owner_authorization_channel": "minimal_paid_canary"},
            {"payload.minimal_paid_canary": True},
            {"correlation_id": {"$regex": "^minimal-paid-"}},
        ],
    }
    rows = list(db[OPS_TASKS_COL].find(q, {"_id": 0}).sort("updated_at", -1).limit(args.limit))
    report = {
        "ok": True,
        "dry_run": not args.apply,
        "matched": len(rows),
        "actions": [],
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
    for t in rows:
        tid = str(t.get("task_id") or "")
        st = str(t.get("status") or "")
        journal = t.get("model_execution_journal") or []
        verified = any(
            isinstance(j, dict) and j.get("execution_verification_class") == "PROVIDER_REAL_EXECUTION_VERIFIED"
            for j in journal
        )
        action = {"task_id": tid, "status_before": st, "verified_llm": verified}
        if args.apply and tid:
            new_st = "completed" if verified else "cancelled"
            db[OPS_TASKS_COL].update_one(
                {"task_id": tid},
                {
                    "$set": {
                        "status": new_st,
                        "updated_at": report["finished_at"],
                        "evidence.minimal_canary_reconcile": {
                            "at": report["finished_at"],
                            "verified_llm": verified,
                            "prior_status": st,
                        },
                    },
                    "$unset": {"resource_guard.active_token": ""},
                },
            )
            action["status_after"] = new_st
        report["actions"].append(action)
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())