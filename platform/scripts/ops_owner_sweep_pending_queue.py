#!/usr/bin/env python3
"""Owner-ordered sweep: cancel every non-terminal OPS row and drain notify noise.

Use when Rafael requests a clean queue (no IDE credits spent). Does not delete rows.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# True terminals only — blocked/partial/failed remain cancellable.
DONE_STATUSES = frozenset(
    {"completed", "done", "cancelled", "canceled", "superseded", "archived"}
)
SWEEP_REASON = "owner_sweep_queue_clean_20261225"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _close_owner_decisions(db, task_ids: set[str], *, dry_run: bool) -> int:
    n = 0
    for col_name in ("ralfia_owner_push_inbox", "owner_push_inbox", "atlas_ops_owner_decisions"):
        if col_name not in db.list_collection_names():
            continue
        col = db[col_name]
        filt = {"task_id": {"$in": list(task_ids)}, "status": {"$in": ["pending", "open", None]}}
        if dry_run:
            n += col.count_documents(filt)
            continue
        res = col.update_many(
            filt,
            {
                "$set": {
                    "status": "superseded",
                    "closed_at": _now(),
                    "closed_reason": SWEEP_REASON,
                }
            },
        )
        n += int(getattr(res, "modified_count", 0) or 0)
    return n


def _drain_alexa_queue(db, task_ids: set[str], *, dry_run: bool) -> int:
    col_name = "ralfia_alexa_announce_queue"
    if col_name not in db.list_collection_names():
        return 0
    col = db[col_name]
    filt = {
        "status": {"$in": ["pending", "speaking"]},
        "$or": [{"task_id": {"$in": list(task_ids)}}, {"event": "auth_request"}],
    }
    if dry_run:
        return col.count_documents(filt)
    res = col.update_many(
        filt,
        {"$set": {"status": "skipped", "skipped_reason": SWEEP_REASON, "skipped_at": _now()}},
    )
    return int(getattr(res, "modified_count", 0) or 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Mutate Mongo (default dry-run)")
    parser.add_argument("--limit", type=int, default=5000)
    args = parser.parse_args()
    dry_run = not args.apply

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime.cursor_ops_runner import cancel_ops_task
    from inneros_core_runtime import dev_swarm_scheduler as dss
    from inneros_core_runtime import interactive_provider_lanes as ipl
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    col = db[OPS_TASKS_COL]
    rows = list(
        col.find({"status": {"$nin": sorted(DONE_STATUSES)}}, {"_id": 0})
        .sort("updated_at", -1)
        .limit(max(1, args.limit))
    )

    cancelled: list[dict] = []
    errors: list[dict] = []
    task_ids: set[str] = set()

    for task in rows:
        tid = str(task.get("task_id") or "")
        if not tid:
            continue
        task_ids.add(tid)
        prior = str(task.get("status") or "")
        if dry_run:
            cancelled.append({"task_id": tid, "prior_status": prior, "title": (task.get("title") or "")[:80]})
            continue
        try:
            out = cancel_ops_task(
                tid,
                owner_actor="RAFAEL",
                reason=SWEEP_REASON,
                channel="owner_sweep_script",
                known_task=task,
            )
            if out.get("ok") and not out.get("already_terminal"):
                cancelled.append({"task_id": tid, "prior_status": prior, "via": "cancel_ops_task"})
            elif out.get("already_terminal"):
                cur = col.find_one({"task_id": tid}, {"_id": 0, "status": 1}) or {}
                cur_st = str(cur.get("status") or "")
                if cur_st not in DONE_STATUSES:
                    col.update_one(
                        {"task_id": tid},
                        {
                            "$set": {
                                "status": "cancelled",
                                "execution_stop": True,
                                "cancel_reason": SWEEP_REASON,
                                "cancelled_at": _now(),
                                "cancelled_by": "RAFAEL",
                                "updated_at": _now(),
                            },
                            "$inc": {"revision": 1},
                        },
                    )
                    cancelled.append({"task_id": tid, "prior_status": cur_st, "via": "force_mongo"})
            elif out.get("ok"):
                cancelled.append({"task_id": tid, "prior_status": prior, "via": "noop_terminal"})
            else:
                errors.append({"task_id": tid, **out})
        except Exception as exc:
            errors.append({"task_id": tid, "error": type(exc).__name__})

    inbox_closed = _close_owner_decisions(db, task_ids, dry_run=dry_run)
    alexa_skipped = _drain_alexa_queue(db, task_ids, dry_run=dry_run)

    lane_reconcile = ipl.reconcile_stale_provider_lanes(dry_run=dry_run)
    backlog = (
        dss.reconcile_coordination_backlog_hygiene(limit=500, dry_run=dry_run)
        if not dry_run
        else {"dry_run": True}
    )

    remaining = col.count_documents({"status": {"$nin": sorted(DONE_STATUSES)}})

    out = {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "sweep_reason": SWEEP_REASON,
        "targeted": len(rows),
        "cancelled_count": len(cancelled),
        "errors_count": len(errors),
        "remaining_non_terminal": remaining,
        "owner_inbox_closed": inbox_closed,
        "alexa_queue_skipped": alexa_skipped,
        "lane_reconcile": {k: lane_reconcile.get(k) for k in ("ok", "dry_run", "actions_count", "counts")},
        "backlog_hygiene": {k: backlog.get(k) for k in ("ok", "reviewed", "action_count", "counts", "dry_run")},
        "cancelled_sample": cancelled[:50],
        "errors_sample": errors[:20],
    }
    evidence = ROOT.parent / "var" / "evidence" / "ops_owner_sweep_pending_queue.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    if not dry_run:
        evidence.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(json.dumps(out, indent=2, default=str))
    return 0 if out["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())