#!/usr/bin/env python3
"""E2E read-only verification for ChatGPT inbox (no SQS re-consume)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MESSAGE_ID = "msg_4abd40290744d298"
PROJECT = "Rafa-Innerchispa/inneros-autonomous-msp"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--message-id", default=MESSAGE_ID)
    ap.add_argument("--apply-backfill", action="store_true")
    args = ap.parse_args()

    from raphiia_openai import mongo_store
    from inneros_core_runtime import technical_report_envelope as tre
    from inneros_core_runtime.memory import agent_messages as am

    col = mongo_store.get_db()["ralfia_agent_messages"]
    doc = col.find_one({"message_id": args.message_id}, {"_id": 0})
    if not doc:
        print(json.dumps({"ok": False, "error": "message_not_found", "message_id": args.message_id}))
        return 2

    enriched = tre.materialize_for_reader(mongo_store._serialize(doc))
    tr = enriched.get("technical_report") or {}

    if args.apply_backfill:
        payload = dict(enriched.get("payload") or {})
        patch = {
            "related_project": enriched.get("related_project"),
            "payload": payload,
            "enrichment_backfill_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        }
        if doc.get("related_project") is None and patch["related_project"]:
            col.update_one({"message_id": args.message_id}, {"$set": patch})

    poll = am.poll_agent_inbox(agent="chatgpt", limit=30, auto_ack=False)
    in_poll = any(str(m.get("message_id")) == args.message_id for m in poll.get("messages", []))

    by_project = am.list_agent_messages(
        agent="chatgpt",
        role="inbox",
        related_project=PROJECT,
        limit=50,
    )
    found_by_project = any(str(m.get("message_id")) == args.message_id for m in by_project.get("messages", []))

    out = {
        "ok": True,
        "message_id": args.message_id,
        "related_project": enriched.get("related_project"),
        "technical_report": tr,
        "poll_visible_with_auto_ack_false": in_poll,
        "findable_by_project": found_by_project,
        "poll_auto_ack": poll.get("auto_ack"),
        "ack_count_in_poll": poll.get("ack_count", 0),
    }
    print(json.dumps(out, indent=2, default=str))
    return 0 if found_by_project and tr.get("sqs", {}).get("received") == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())