#!/usr/bin/env python3
"""Export OPS + dossier index to GCS for continuity when homelab is down (run on Intel)."""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone

BUCKET = os.environ.get("INNEROS_CONTINUITY_GCS_BUCKET", "inneros-continuity-pcdoctor")
PREFIX = os.environ.get("INNEROS_CONTINUITY_GCS_PREFIX", "coordination")


def _snapshot() -> dict:
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    open_ops = list(
        db[OPS_TASKS_COL].find(
            {"status": {"$nin": ["completed", "superseded", "cancelled"]}},
            {"_id": 0, "task_id": 1, "status": 1, "title": 1, "revision": 1, "updated_at": 1, "project_id": 1},
        ).limit(500)
    )
    dossiers = list(
        db["inneros_project_dossiers"].find(
            {},
            {"_id": 0, "project_id": 1, "title": 1, "updated_at": 1, "notion_page_url": 1},
        ).limit(200)
    )
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "open_ops_count": len(open_ops),
        "open_ops": open_ops,
        "dossiers": dossiers,
        "source": "intel_mongo",
    }


def main() -> int:
    data = _snapshot()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    local_path = f"/tmp/inneros_continuity_{stamp}.json"
    with open(local_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
    dest = f"gs://{BUCKET}/{PREFIX}/inneros_continuity_{stamp}.json"
    proc = subprocess.run(["gcloud", "storage", "cp", local_path, dest], capture_output=True, text=True)
    latest = f"gs://{BUCKET}/{PREFIX}/LATEST.json"
    subprocess.run(["gcloud", "storage", "cp", local_path, latest], capture_output=True, text=True)
    out = {"ok": proc.returncode == 0, "dest": dest, "latest": latest, "stderr": (proc.stderr or "")[:500]}
    print(json.dumps(out, indent=2))
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())