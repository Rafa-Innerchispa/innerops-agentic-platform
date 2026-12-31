#!/usr/bin/env python3
"""E2E read-only verification for ChatGPT inbox (no SQS re-consume)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MESSAGE_ID = "msg_4abd40290744d298"
PROJECT = "Rafa-Innerchispa/inneros-autonomous-msp"
CORRELATION = "aws-iam-202111353246-20261201"


def _acceptance_checks(tr: dict) -> dict[str, bool]:
    sqlite = tr.get("sqlite") or {}
    sqs = tr.get("sqs") or {}
    inf = tr.get("inference") or {}
    return {
        "related_project": tr.get("related_project") == PROJECT,
        "event_origin": tr.get("event_origin") == "aws_msp_lab_synthetic_alarm",
        "stage_status": tr.get("stage_status") == "PASS",
        "sqs_received": sqs.get("received") == 1,
        "sqs_processed": sqs.get("processed") == 1,
        "sqs_deleted": sqs.get("deleted") == 1,
        "sqs_duplicates": sqs.get("duplicates") == 0,
        "sqs_retry_pending": sqs.get("retry_pending") == 0,
        "request_id": inf.get("request_id") == "chatcmpl-98869eccedaf652d",
        "latency_ms": abs(float(inf.get("latency_ms") or 0) - 4313.9) < 0.2,
        "tokens_in": inf.get("tokens_in") == 106,
        "tokens_out": inf.get("tokens_out") == 284,
        "tokens_total": inf.get("tokens_total") == 390,
        "sqlite_incidents": sqlite.get("incidents") == 1,
        "sqlite_revisions": sqlite.get("revisions") == 4,
        "journal_chain_valid": sqlite.get("journal_chain_valid") is True,
        "evidence_chain_valid": sqlite.get("evidence_chain_valid") is True,
        "ack_recorded": (tr.get("ack") or {}).get("recorded") is True,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--message-id", default=MESSAGE_ID)
    ap.add_argument("--apply-backfill", action="store_true")
    args = ap.parse_args()

    from raphiia_openai import mongo_store
    from inneros_core_runtime import technical_report_envelope as tre
    from inneros_core_runtime.memory import agent_messages as am

    col = mongo_store.get_db()["ralfia_agent_messages"]
    doc_before = col.find_one({"message_id": args.message_id}, {"_id": 0})
    if not doc_before:
        print(json.dumps({"ok": False, "error": "message_not_found", "message_id": args.message_id}))
        return 2

    ack_before = doc_before.get("acknowledged_at")
    tr_before = (doc_before.get("payload") or {}).get("technical_report", {}).get("sqlite", {})

    enriched = tre.materialize_for_reader(mongo_store._serialize(doc_before))
    tr = enriched.get("technical_report") or {}
    checks = _acceptance_checks(tr)

    backfill_applied = False
    if args.apply_backfill:
        payload = dict(enriched.get("payload") or {})
        patch = {
            "related_project": enriched.get("related_project") or doc_before.get("related_project"),
            "payload": payload,
            "enrichment_backfill_at": datetime.now(timezone.utc).isoformat(),
        }
        col.update_one({"message_id": args.message_id}, {"$set": patch})
        backfill_applied = True

    doc_after = col.find_one({"message_id": args.message_id}, {"_id": 0})
    enriched_after = tre.materialize_for_reader(mongo_store._serialize(doc_after))
    tr_after = enriched_after.get("technical_report") or {}
    checks_after = _acceptance_checks(tr_after)

    poll = am.poll_agent_inbox(agent="chatgpt", limit=30, auto_ack=False)
    poll_msg = next((m for m in poll.get("messages", []) if str(m.get("message_id")) == args.message_id), None)
    poll_tr = (poll_msg or {}).get("technical_report") or (poll_msg or {}).get("payload", {}).get("technical_report") or {}
    poll_sqlite = poll_tr.get("sqlite") or tr_after.get("sqlite") or {}

    by_project = am.list_agent_messages(
        agent="chatgpt",
        role="inbox",
        related_project=PROJECT,
        limit=50,
    )
    found_by_project = any(str(m.get("message_id")) == args.message_id for m in by_project.get("messages", []))

    out = {
        "ok": all(checks_after.values()),
        "message_id": args.message_id,
        "correlation_id": CORRELATION,
        "related_project": enriched_after.get("related_project"),
        "checks": checks_after,
        "before_sqlite_chain": {
            "journal_chain_valid": tr_before.get("journal_chain_valid"),
            "evidence_chain_valid": tr_before.get("evidence_chain_valid"),
        },
        "after_sqlite_chain": {
            "journal_chain_valid": (tr_after.get("sqlite") or {}).get("journal_chain_valid"),
            "evidence_chain_valid": (tr_after.get("sqlite") or {}).get("evidence_chain_valid"),
        },
        "poll_sqlite_chain": {
            "journal_chain_valid": poll_sqlite.get("journal_chain_valid"),
            "evidence_chain_valid": poll_sqlite.get("evidence_chain_valid"),
        },
        "poll_visible_with_auto_ack_false": poll_msg is not None,
        "findable_by_project": found_by_project,
        "poll_auto_ack": poll.get("auto_ack"),
        "ack_count_in_poll": poll.get("ack_count", 0),
        "acknowledged_at_unchanged": doc_after.get("acknowledged_at") == ack_before,
        "backfill_applied": backfill_applied,
        "materialize_checks_before_backfill": checks,
    }
    print(json.dumps(out, indent=2, default=str))
    poll_chain_ok = poll_sqlite.get("evidence_chain_valid") is True and poll_sqlite.get("journal_chain_valid") is True
    return 0 if out["ok"] and found_by_project and poll_chain_ok and out["acknowledged_at_unchanged"] else 1


if __name__ == "__main__":
    raise SystemExit(main())