#!/usr/bin/env python3
"""Enqueue inbox message for Codex to claim ops_bc3da7f6642e (Intel Mongo)."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

import pymongo

db = pymongo.MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
col = db["ralfia_agent_messages"]
now = datetime.now(timezone.utc).isoformat()
body = (
    "Owner autorización vigente. Reclama ops_bc3da7f6642e (Carril D): "
    "repo Rafa-Innerchispa/innerops-agentic-platform, execution_lane D. "
    "codex_claim_ops_task + bootstrap. No migrar ERP sin cutover reversible."
)
mid = "msg_" + hashlib.sha256(f"codex-bc3da7-{now}".encode()).hexdigest()[:16]
doc = {
    "message_id": mid,
    "from_agent": "cursor",
    "target_agent": "codex",
    "message_type": "message",
    "title": "[Carril D] Reclamar ops_bc3da7f6642e",
    "body": body,
    "correlation_id": "ops_bc3da7f6642e",
    "created_at": now,
    "read": False,
    "task_id": "ops_bc3da7f6642e",
}
col.insert_one(doc)
print({"ok": True, "message_id": mid, "target": "codex"})