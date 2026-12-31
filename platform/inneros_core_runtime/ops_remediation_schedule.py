"""Event-driven remediation scheduling (additive fields only — no status changes here)."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from raphiia_openai import mongo_store, ralfia_time

REASONS = frozenset(
    {
        "gate_denied",
        "temporal_deferred",
        "execution_failure",
        "pending_temporal",
        "headless_zombie",
        "binding_failure",
        "mirror_failed",
        "mirror_blocked",
        "gate_denied",
        "manual",
        "safety_net",
        "review_changes_required",
    }
)


def events_enabled() -> bool:
    return os.getenv("INNEROS_REMEDIATION_EVENTS", "1").strip().lower() in {"1", "true", "yes", "on"}


def _parse_ts(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def schedule_ops_remediation(
    task_id: str,
    reason: str,
    *,
    delay_seconds: float = 0,
    source: str = "unknown",
) -> dict[str, Any]:
    """Queue one task for AG-61 drain. Does not mutate status / claim / workflow."""
    tid = (task_id or "").strip()
    if not tid or not tid.startswith("ops_"):
        return {"ok": False, "skipped": "invalid_task_id"}
    if not events_enabled():
        return {"ok": False, "skipped": "remediation_events_disabled"}
    why = (reason or "manual").strip().lower()[:80]
    if why not in REASONS:
        why = why[:80] or "manual"

    delay = max(0.0, float(delay_seconds or 0))
    due = datetime.now(timezone.utc) + timedelta(seconds=delay)
    due_iso = due.isoformat()

    db = mongo_store.get_db()
    existing = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"remediation_due_at": 1, "payload": 1}) or {}
    payload = existing.get("payload") if isinstance(existing.get("payload"), dict) else {}
    if payload.get("remediation_forbidden") is True:
        return {"ok": False, "skipped": "remediation_forbidden", "task_id": tid}

    prev_due = _parse_ts(existing.get("remediation_due_at"))
    if prev_due and prev_due <= due.astimezone(timezone.utc):
        return {"ok": True, "task_id": tid, "kept_earlier_due": existing.get("remediation_due_at")}

    now = ralfia_time.now_utc_iso()
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "remediation_due_at": due_iso,
                "remediation_reason": why,
                "remediation_scheduled_source": (source or "")[:120],
                "remediation_scheduled_at": now,
            },
        },
    )
    nudge_drainer()
    return {"ok": True, "task_id": tid, "remediation_due_at": due_iso, "reason": why}


def clear_remediation_due(task_id: str) -> None:
    mongo_store.get_db()[OPS_TASKS_COL].update_one(
        {"task_id": (task_id or "").strip()},
        {
            "$unset": {
                "remediation_due_at": "",
                "remediation_reason": "",
            },
        },
    )


def coordination_recently_active(*, within_minutes: int = 45) -> bool:
    if os.getenv("INNEROS_REMEDIATION_ARMED", "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(5, within_minutes))
    db = mongo_store.get_db()
    row = db[OPS_TASKS_COL].find_one(
        {"updated_at": {"$gte": cutoff.isoformat()}},
        {"_id": 0, "task_id": 1},
        sort=[("updated_at", -1)],
    )
    return bool(row)


def nudge_drainer() -> dict[str, Any]:
    """Best-effort immediate drain (systemd oneshot). Never raises."""
    if os.getenv("INNEROS_REMEDIATION_NUDGE", "1").strip().lower() in {"0", "false", "no"}:
        return {"ok": True, "skipped": "nudge_disabled"}
    try:
        snap = mongo_store.get_coordination_state("ops_remediation_nudge_lock")
        lock = (snap.get("state") or {}) if snap.get("ok") else {}
        last = _parse_ts(lock.get("at"))
        if last and (datetime.now(timezone.utc) - last).total_seconds() < 5:
            return {"ok": True, "skipped": "nudge_debounced"}
        mongo_store.upsert_coordination_state(
            key="ops_remediation_nudge_lock",
            data={"at": datetime.now(timezone.utc).isoformat()},
        )
    except Exception:
        pass
    unit = os.getenv("INNEROS_REMEDIATION_DRAINER_UNIT", "inneros-ops-remediation-drainer.service")
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "start", unit],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return {"ok": proc.returncode == 0, "unit": unit, "stderr": (proc.stderr or "")[:200]}
    except Exception as exc:
        return {"ok": False, "skipped": "nudge_unavailable", "detail": str(exc)[:160]}


def list_due_task_ids(*, limit: int = 20) -> list[str]:
    now = datetime.now(timezone.utc).isoformat()
    db = mongo_store.get_db()
    rows = db[OPS_TASKS_COL].find(
        {"remediation_due_at": {"$exists": True, "$lte": now}},
        {"_id": 0, "task_id": 1},
    ).sort("remediation_due_at", 1).limit(max(1, min(limit, 50)))
    return [str(r.get("task_id") or "") for r in rows if r.get("task_id")]