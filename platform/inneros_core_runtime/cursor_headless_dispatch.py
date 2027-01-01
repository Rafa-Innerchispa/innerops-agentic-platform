"""Spawn headless Cursor execute_one worker (shared by autopilot and claim paths)."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime.cursor_headless_policy import MAX_AUTOMATIC_DISPATCHES, headless_denial
from inneros_core_runtime import headless_worker_runtime as hwr
from raphiia_openai import mongo_store


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def headless_execute_enabled() -> bool:
    return os.getenv("INNEROS_CURSOR_HEADLESS_EXECUTE", "1").strip().lower() in {"1", "true", "yes"}


def _headless_log_path(task_id: str) -> Path:
    root = Path(__file__).resolve().parents[1]
    log_dir = root.parent / "var" / "evidence" / "headless"
    log_dir.mkdir(parents=True, exist_ok=True)
    safe = task_id.replace("/", "_")
    return log_dir / f"{safe}-{_now().replace(':', '')}.log"


def _headless_unit_name(task_id: str) -> str:
    """Return a bounded, collision-resistant systemd unit name."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", task_id).strip("-.") or "task"
    digest = hashlib.sha256(task_id.encode("utf-8")).hexdigest()[:10]
    return f"inneros-cursor-headless-{safe[:96]}-{digest}.service"


def _clear_spawn_reservation(db: Any, task_id: str, host: str) -> None:
    db[OPS_TASKS_COL].update_one(
        {"task_id": task_id, "headless_execution_host": host},
        {
            "$unset": {
                "headless_execution_started_at": "",
                "headless_execution_host": "",
                "cursor_execution_host": "",
                "cursor_execution_role": "",
                "headless_execution_unit": "",
            }
        },
    )


def spawn_headless_execute(task_id: str, *, force_retry: bool = False) -> dict[str, Any]:
    """Reserve lane and start cursor_ops_headless_execute_one in background."""
    from inneros_core_runtime import cursor_headless_lanes as lanes

    tid = (task_id or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    if not headless_execute_enabled():
        return {"ok": False, "error": "headless_execute_disabled"}
    if not lanes.is_ha_execution_node():
        return {"ok": False, "error": "not_ha_execution_node"}
    if lanes.available_slots() <= 0 and not force_retry:
        return {"ok": False, "error": "no_available_slots", "lanes": lanes.lane_status()}

    host = lanes.hostname()
    db = mongo_store.get_db()
    task = db[OPS_TASKS_COL].find_one({"task_id": tid}) or {}
    denied = headless_denial(task)
    if denied:
        return {"ok": False, "task_id": tid, "error": denied}
    if force_retry:
        db[OPS_TASKS_COL].update_one(
            {"task_id": tid, "assignee": "cursor"},
            {
                "$unset": {
                    "headless_execution_started_at": "",
                    "headless_execution_finished_at": "",
                    "headless_execution_pid": "",
                    "headless_execution_unit": "",
                },
                "$set": {"updated_at": _now()},
            },
        )
    # Same defect as the paid dispatcher: a task parked in awaiting_<provider>_claim
    # was invisible to this filter even though the policy admitted it.
    from inneros_core_runtime import ops_deploy_execution_pause as _odep

    cursor_filter: dict[str, Any] = {
        "task_id": tid,
        "status": {"$in": ["in_progress", "claimed", "running", "awaiting_cursor_claim"]},
        "headless_execution_started_at": {"$exists": False},
        "superseded_by": {"$in": [None, ""]},
        "execution_stop": {"$exists": False},
        "claim_token": task["claim_token"],
        "owner_authorized_at": task["owner_authorized_at"],
        "execution_lane": task.get("execution_lane"),
        "payload.execution_lane": (task.get("payload") or {}).get("execution_lane"),
        "headless_last_result.completion_submitted": {"$ne": True},
        "$or": [
            {"headless_dispatch_attempts": {"$exists": False}},
            {"headless_dispatch_attempts": {"$lt": MAX_AUTOMATIC_DISPATCHES, "$gte": 0}},
        ],
        "execution_paused_for_deploy": {"$ne": True},
    }
    if not _odep.owner_autonomous_dispatch_unlocked(task):
        cursor_filter["do_not_auto_dispatch"] = {"$ne": True}
        cursor_filter["payload.do_not_auto_dispatch"] = {"$ne": True}

    from inneros_core_runtime.ops_headless_execution_policy import owner_run_reservation

    grant_filter, grant_set = owner_run_reservation(task, now=_now())
    cursor_filter.update(grant_filter)

    reserved = db[OPS_TASKS_COL].find_one_and_update(
        cursor_filter,
        {
            "$set": {
                "headless_execution_started_at": _now(),
                "headless_execution_host": host,
                "cursor_execution_host": host,
                "cursor_execution_role": lanes.node_role(),
                "updated_at": _now(),
                **grant_set,
            },
            "$inc": {"revision": 1, "headless_dispatch_attempts": 1},
        },
        return_document=True,
    )
    if not reserved:
        return {"ok": False, "task_id": tid, "error": "not_claimed_or_already_started"}

    root = Path(__file__).resolve().parents[1]
    py = hwr.resolve_headless_python(platform_root=root)
    script = root / "scripts" / "cursor_ops_headless_execute_one.py"
    log_path = _headless_log_path(tid)
    unit = _headless_unit_name(tid)
    env_file = root / ".env"
    command = [
        "systemd-run",
        "--user",
        "--quiet",
        "--collect",
        f"--unit={unit}",
        "--property=Type=exec",
        f"--property=WorkingDirectory={root}",
        f"--property=EnvironmentFile=-{env_file}",
        f"--property=Environment=PYTHONPATH={root}",
        f"--property=StandardOutput=append:{log_path}",
        f"--property=StandardError=append:{log_path}",
        str(py),
        str(script),
        "--task-id",
        tid,
    ]
    try:
        launch, unit = hwr.systemd_run_transient(unit=unit, command=command, cwd=root)
        if launch.returncode != 0:
            _clear_spawn_reservation(db, tid, host)
            return {
                "ok": False,
                "task_id": tid,
                "error": "worker_spawn_failed",
                "detail": (launch.stderr or launch.stdout or "systemd_run_failed")[-500:],
            }
        pid_probe = subprocess.run(
            ["systemctl", "--user", "show", unit, "--property=MainPID", "--value"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        pid_text = pid_probe.stdout.strip() if pid_probe.returncode == 0 else ""
        pid = int(pid_text) if pid_text.isdigit() else 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        _clear_spawn_reservation(db, tid, host)
        return {"ok": False, "task_id": tid, "error": "worker_spawn_failed", "detail": type(exc).__name__}

    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": {
                "headless_execution_pid": pid,
                "headless_execution_unit": unit,
                "headless_log_path": str(log_path),
            }
        },
    )
    return {
        "ok": True,
        "task_id": tid,
        "pid": pid,
        "unit": unit,
        "host": host,
        "log_path": str(log_path),
    }
