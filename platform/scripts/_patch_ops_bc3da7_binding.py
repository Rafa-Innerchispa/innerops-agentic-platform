#!/usr/bin/env python3
"""One-shot: fix repo binding for ops_bc3da7f6642e (carril D)."""
from __future__ import annotations

from datetime import datetime, timezone

import pymongo

col = pymongo.MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]["ralfia_ops_tasks"]
tid = "ops_bc3da7f6642e"
now = datetime.now(timezone.utc).isoformat()
r = col.update_one(
    {"task_id": tid},
    {
        "$set": {
            "repo": "Rafa-Innerchispa/innerops-agentic-platform",
            "claim_error": "",
            "payload.execution_lane": "D",
            "payload.lane_label": "administration_erp_proxmox",
            "updated_at": now,
            "updated_by": "cursor_phase1_binding",
        }
    },
)
doc = col.find_one({"task_id": tid}, {"_id": 0, "task_id": 1, "repo": 1, "status": 1, "assignee": 1, "claim_error": 1})
print({"modified": r.modified_count, "task": doc})