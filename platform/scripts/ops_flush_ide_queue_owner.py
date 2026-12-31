#!/usr/bin/env python3
"""Supersede all non-terminal OPS for antigravity/codex/cursor (owner clean-slate for ntfy tests)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PROVIDERS = ("antigravity", "codex", "cursor")
NON_TERMINAL = frozenset({
    "queued",
    "claimed",
    "in_progress",
    "verification",
    "blocked",
    "proposed",
    "ready",
    "pending_human_review",
    "waiting_for_binding",
    "expired",
    "awaiting_cursor_claim",
    "awaiting_antigravity_claim",
    "awaiting_codex_claim",
})


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    dry = not args.apply
    now = datetime.now(timezone.utc).isoformat()

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    col = mongo_store.get_db()[OPS_TASKS_COL]
    moved: list[dict] = []
    for prov in PROVIDERS:
        filt = {
            "$or": [
                {"assignee": prov},
                {"assigned_to": prov},
                {"preferred_provider": prov},
                {"owner": prov},
            ],
            "status": {"$in": sorted(NON_TERMINAL)},
        }
        for task in col.find(filt, {"task_id": 1, "status": 1, "title": 1}):
            tid = str(task.get("task_id") or "")
            if not tid:
                continue
            if dry:
                moved.append({"task_id": tid, "prior": task.get("status"), "provider": prov})
                continue
            col.update_one(
                {"task_id": tid},
                {
                    "$set": {
                        "status": "superseded",
                        "superseded_at": now,
                        "superseded_by": "ops_flush_ide_queue_owner",
                        "superseded_reason": "owner_clean_slate_ntfy",
                        "do_not_auto_dispatch": True,
                        "updated_at": now,
                        "last_progress": "Superseded — cola IDE vacía (owner)",
                    },
                    "$unset": {"claim_token": "", "lease_until": ""},
                    "$inc": {"revision": 1},
                },
            )
            moved.append({"task_id": tid, "prior": task.get("status"), "provider": prov})

    remaining = {
        p: col.count_documents(
            {
                "$or": [{"assignee": p}, {"preferred_provider": p}],
                "status": {"$nin": ["completed", "cancelled", "superseded", "archived", "failed"]},
            }
        )
        for p in PROVIDERS
    }
    out = {"ok": True, "dry_run": dry, "superseded_count": len(moved), "moved": moved, "remaining": remaining}
    ev = ROOT.parent / "var" / "evidence" / "ops_flush_ide_queue_owner.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    if not dry:
        ev.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())