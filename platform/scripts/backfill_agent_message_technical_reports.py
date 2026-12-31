#!/usr/bin/env python3
"""Idempotent backfill: related_project + payload.technical_report on agent messages."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from raphiia_openai import mongo_store
from inneros_core_runtime import technical_report_envelope as tre


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--target-agent", default=None)
    args = ap.parse_args()

    col = mongo_store.get_db()["ralfia_agent_messages"]
    filt: dict = {"$or": [{"related_project": None}, {"related_project": {"$exists": False}}]}
    if args.target_agent:
        ta = args.target_agent.lower()
        filt = {
            "$and": [
                filt,
                {"$or": [{"target_agent": ta}, {"recipient": ta}]},
            ]
        }
    cursor = col.find(filt, {"_id": 0}).sort([("created_at", -1)]).limit(max(1, args.limit))
    scanned = updated = 0
    for doc in cursor:
        scanned += 1
        enriched = tre.materialize_for_reader(mongo_store._serialize(doc))
        project = enriched.get("related_project")
        tr = enriched.get("technical_report")
        if not project and not tr:
            continue
        payload = dict(enriched.get("payload") or {})
        patch = {
            "related_project": project,
            "payload": payload,
            "enrichment_backfill_at": datetime.now(timezone.utc).isoformat(),
        }
        if args.apply:
            col.update_one({"message_id": doc.get("message_id")}, {"$set": patch})
        updated += 1
    print({"ok": True, "scanned": scanned, "would_update": updated, "applied": args.apply})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())