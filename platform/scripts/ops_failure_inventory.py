#!/usr/bin/env python3
"""Inventario de tareas OPS: no terminales + razones de fallo/bloqueo (Mongo vivo).

«No terminales» = sin cierre en Mongo (p. ej. in_progress, verification, blocked),
no confundir con «criminales» ni con archivadas a propósito.

Uso (Intel con PYTHONPATH=platform):
  ./venv/bin/python3 scripts/ops_failure_inventory.py
  ./venv/bin/python3 scripts/ops_failure_inventory.py --days 14 --json /tmp/ops_inv.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TERMINAL = frozenset(
    {
        "completed",
        "done",
        "cancelled",
        "canceled",
        "superseded",
        "archived",
    }
)

FAILURE_BUCKETS = (
    "execution_node_mismatch",
    "required evidence missing",
    "repo_not_allowlisted",
    "worktree",
    "claim_token",
    "lease_expired",
    "execution_binding_blocked",
    "credit_conservation",
    "pending_temporal_completion",
    "pending_requirements_amendments",
    "do_not_auto_dispatch",
    "command_not_allowlisted",
    "text_only_headless",
    "global_completion_gate",
    "synthetic_provider",
)


def _parse_ts(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _failure_keys(task: dict) -> list[str]:
    keys: list[str] = []
    for field in (
        "blocker",
        "claim_error",
        "completion_gate_error",
        "temporal_gate_error",
        "owner_outcome_class",
    ):
        v = task.get(field)
        if v:
            keys.append(f"{field}:{v}")
    ev = task.get("evidence") if isinstance(task.get("evidence"), dict) else {}
    for k in ("error", "gate_error", "notes", "receipt_error"):
        if ev.get(k):
            keys.append(f"evidence.{k}:{str(ev[k])[:120]}")
    blob = json.dumps(task, default=str).lower()
    for marker in FAILURE_BUCKETS:
        if marker in blob:
            keys.append(f"marker:{marker}")
    return keys or ["unknown"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30, help="ventana para fallidas recientes")
    ap.add_argument("--json", type=str, default="", help="ruta para volcar reporte JSON")
    args = ap.parse_args()

    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    col = db["ralfia_ops_tasks"]

    non_terminal = list(col.find({"status": {"$nin": list(TERMINAL)}}, {"_id": 0}))
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, args.days))
    failed_recent = [
        t
        for t in col.find({"status": "failed"}, {"_id": 0})
        if (_parse_ts(t.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc)) >= cutoff
    ]

    status_counts = Counter(t.get("status") for t in non_terminal)
    fail_reasons = Counter()
    by_reason: dict[str, list[str]] = defaultdict(list)
    for t in failed_recent:
        for key in _failure_keys(t):
            fail_reasons[key] += 1
            tid = str(t.get("task_id") or "")
            if len(by_reason[key]) < 8:
                by_reason[key].append(tid)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "non_terminal_count": len(non_terminal),
        "non_terminal_by_status": dict(status_counts),
        "non_terminal_samples": [
            {
                "task_id": t.get("task_id"),
                "status": t.get("status"),
                "assignee": t.get("assignee"),
                "title": (t.get("title") or "")[:90],
            }
            for t in sorted(
                non_terminal,
                key=lambda x: str(x.get("updated_at") or ""),
                reverse=True,
            )[:25]
        ],
        f"failed_last_{args.days}d_count": len(failed_recent),
        "failed_reason_top": fail_reasons.most_common(30),
        "failed_task_ids_by_marker": {k: v for k, v in by_reason.items()},
    }

    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())