"""Fence synthetic provider canaries that retry forever without executing.

Real owner work (do_not_auto_dispatch, no synthetic_canary flag) is never
superseded here. Orphan canaries that bounce claim → expire → reclaim must
stop after a revision or age budget so they cannot crowd the Cursor lane.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store

TERMINAL = frozenset(
    {
        "completed",
        "done",
        "failed",
        "cancelled",
        "canceled",
        "superseded",
        "archived",
    }
)

_DEFAULT_MAX_REVISION = 50
_DEFAULT_MAX_AGE_HOURS = 24.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_synthetic_canary(task: dict[str, Any]) -> bool:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("synthetic_canary") is True:
        return True
    if str(task.get("owner_authorization_channel") or "") == "synthetic_canary":
        return True
    if str(payload.get("execution_mode") or "").strip().upper() == "SYNTHETIC_CANARY":
        return True
    return False


def _max_revision() -> int:
    raw = os.getenv("INNEROS_SYNTHETIC_CANARY_MAX_REVISION", str(_DEFAULT_MAX_REVISION)).strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return _DEFAULT_MAX_REVISION


def _max_age_hours() -> float:
    raw = os.getenv("INNEROS_SYNTHETIC_CANARY_MAX_AGE_HOURS", str(_DEFAULT_MAX_AGE_HOURS)).strip()
    try:
        return max(1.0, float(raw))
    except ValueError:
        return _DEFAULT_MAX_AGE_HOURS


def should_fence_synthetic_canary(task: dict[str, Any]) -> tuple[bool, str]:
    if not is_synthetic_canary(task):
        return False, ""
    if bool(task.get("do_not_auto_dispatch")):
        return False, ""
    status = str(task.get("status") or "").strip().lower()
    if status in TERMINAL:
        return False, ""
    try:
        rev = int(task.get("revision") or 0)
    except (TypeError, ValueError):
        rev = 0
    if rev >= _max_revision():
        return True, "synthetic_canary_revision_budget"
    created = _parse_ts(task.get("created_at"))
    if created is not None:
        age_h = (datetime.now(timezone.utc) - created).total_seconds() / 3600.0
        if age_h >= _max_age_hours():
            return True, "synthetic_canary_age_budget"
    return False, ""


def fence_synthetic_canary(task: dict[str, Any], *, db: Any | None = None) -> dict[str, Any]:
    tid = str(task.get("task_id") or "").strip()
    ok, reason = should_fence_synthetic_canary(task)
    if not tid:
        return {"ok": False, "fenced": False, "error": "task_id_required"}
    if not ok:
        return {"ok": True, "fenced": False, "task_id": tid}
    coll_db = db if db is not None else mongo_store.get_db()
    now = _now()
    res = coll_db[OPS_TASKS_COL].update_one(
        {"task_id": tid, "status": {"$nin": sorted(TERMINAL)}},
        {
            "$set": {
                "status": "superseded",
                "superseded_at": now,
                "superseded_reason": reason,
                "execution_stop": True,
                "updated_at": now,
                "claim_error": f"canary_fence:{reason}",
            },
            "$unset": {
                "claim_token": "",
                "claimed_at": "",
                "claimed_by": "",
                "lease_until": "",
                "claim_host": "",
                "headless_execution_started_at": "",
                "headless_execution_pid": "",
                "headless_execution_host": "",
            },
            "$inc": {"revision": 1},
        },
    )
    matched = getattr(res, "matched_count", 1)
    matched_n = matched if isinstance(matched, int) else 1
    return {
        "ok": True,
        "fenced": matched_n > 0,
        "task_id": tid,
        "reason": reason,
        "status": "superseded" if matched_n > 0 else str(task.get("status") or ""),
    }


def fence_over_budget_synthetic_canaries(*, limit: int = 20, db: Any | None = None) -> dict[str, Any]:
    coll_db = db if db is not None else mongo_store.get_db()
    rows = list(
        coll_db[OPS_TASKS_COL]
        .find(
            {
                "status": {"$nin": sorted(TERMINAL)},
                "$or": [
                    {"payload.synthetic_canary": True},
                    {"owner_authorization_channel": "synthetic_canary"},
                    {"payload.execution_mode": "SYNTHETIC_CANARY"},
                ],
            },
            {"_id": 0},
        )
        .sort("updated_at", 1)
        .limit(max(5, min(int(limit) * 4, 80)))
    )
    fenced: list[dict[str, Any]] = []
    for task in rows:
        if len(fenced) >= limit:
            break
        out = fence_synthetic_canary(task, db=coll_db)
        if out.get("fenced"):
            fenced.append({"task_id": out.get("task_id"), "reason": out.get("reason")})
    return {"ok": True, "fenced": fenced, "scanned": len(rows)}
