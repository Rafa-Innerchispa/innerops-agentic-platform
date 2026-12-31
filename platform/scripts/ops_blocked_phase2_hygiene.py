#!/usr/bin/env python3
"""Phase-2: supersede blocked noise; keep MSP and owner-beneficial work."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PROTECT = frozenset({
    "ops_d635d2904521",  # MSP AMD
    "ops_e679506768fa",  # OpportunityOps E2E
    "ops_16f031d942a4",  # MergeTober
    "ops_582f4f53b414",  # Meta 2026 repo
    "ops_4dd8ffefac0b",  # Alexa physical E2E
})
NOISE = re.compile(
    r"CONCURRENCY_E2E|lane smoke|Carril [A-D] · interno|VERIFY PR\d+|"
    r"local execution: Rafa-Innerchispa/innerops-agentic-platform|"
    r"ACT III FINAL FREEZE|Judge Console — frontend|Gemini 4 Argon|"
    r"HyperLoom R9700|AMD Academy MC3|ACT III Project Runtime Registry|"
    r"REINTENTO AMD restaurado: vLLM|Ambient Guardian.*(?:regression|verification|wow-demo)",
    re.I,
)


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
    rows = list(col.find({"status": "blocked"}, {"_id": 0}))
    moved = []
    kept = []
    for task in rows:
        tid = str(task.get("task_id") or "")
        title = str(task.get("title") or "")
        if tid in PROTECT or not NOISE.search(title):
            kept.append({"task_id": tid, "title": title[:70]})
            continue
        patch = {
            "$set": {
                "status": "superseded",
                "superseded_at": _now(),
                "superseded_by": "ops_blocked_phase2_hygiene",
                "superseded_reason": "blocked_noise_batch_20261129",
                "do_not_auto_dispatch": True,
                "updated_at": _now(),
            },
            "$inc": {"revision": 1},
        }
        if not dry:
            col.update_one({"task_id": tid}, patch)
        moved.append({"task_id": tid, "title": title[:70]})

    out = {
        "ok": True,
        "dry_run": dry,
        "superseded_count": len(moved),
        "kept_count": len(kept),
        "superseded": moved,
        "kept_sample": kept[:20],
    }
    ev = ROOT.parent / "var" / "evidence" / "ops_blocked_phase2_hygiene.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())