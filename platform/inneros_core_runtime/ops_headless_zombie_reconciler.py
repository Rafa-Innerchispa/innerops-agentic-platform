"""Recover ops tasks stuck in_progress/claimed with dead headless workers or spawn failures."""

from __future__ import annotations

import os
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import interactive_ops_runner as ior
from raphiia_openai import mongo_store, ralfia_time

_HEADLESS_PROVIDERS = frozenset({"cursor", "codex", "antigravity", "gemini"})

# Spawn refusals that mean "IDE / frozen automation", not a dead worker.
_NON_ZOMBIE_SPAWN_ERRORS = frozenset(
    {
        "execution_automation_frozen",
        "interactive_handoff_only",
        "do_not_auto_dispatch",
        "headless_execute_disabled",
        "not_ha_execution_node",
        "not_claimed_or_already_started",
    }
)


def _pid_alive(pid: int) -> bool:
    return pid > 0 and os.path.exists(f"/proc/{pid}")


def _payload(task: dict[str, Any]) -> dict[str, Any]:
    payload = task.get("payload")
    return payload if isinstance(payload, dict) else {}


def _is_interactive_executor(task: dict[str, Any]) -> bool:
    """Cursor/Codex/Gemini IDE claim: no headless PID is expected."""
    lane = str(task.get("execution_lane") or "").lower()
    runner = str(task.get("runner") or "").lower()
    if "interactive" in lane or "interactive" in runner:
        return True
    if task.get("do_not_auto_dispatch") is True:
        return True
    if _payload(task).get("do_not_auto_dispatch") is True:
        return True
    try:
        from inneros_core_runtime.ops_deploy_execution_pause import execution_automation_frozen

        if execution_automation_frozen(task):
            return True
    except Exception:
        pass
    return False


def is_protected_interactive_claim(task: dict[str, Any]) -> bool:
    """Live Cursor/Codex/Gemini IDE lease: reconcilers must not release it."""
    return _is_interactive_executor(task) and _live_claim(task)


def _live_claim(task: dict[str, Any]) -> bool:
    """True only with a claim token AND a future lease_until (empty lease ≠ live)."""
    if not str(task.get("claim_token") or "").strip():
        return False
    lease = str(task.get("lease_until") or "").strip()
    if not lease:
        return False
    from datetime import datetime, timezone

    try:
        until = datetime.fromisoformat(lease.replace("Z", "+00:00"))
    except ValueError:
        return False
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until > datetime.now(timezone.utc)


def _spawn_failed(task: dict[str, Any]) -> tuple[bool, str]:
    last = task.get("headless_spawn_last") if isinstance(task.get("headless_spawn_last"), dict) else {}
    if not last:
        return False, ""
    if last.get("ok") is False:
        err = str(last.get("error") or "spawn_failed")
        key = err.strip().lower()
        if key in _NON_ZOMBIE_SPAWN_ERRORS or any(k in key for k in _NON_ZOMBIE_SPAWN_ERRORS):
            return False, ""
        return True, err
    return False, ""


def _is_zombie(task: dict[str, Any]) -> tuple[bool, str]:
    status = str(task.get("status") or "").lower()
    # Verification means completion was already handed off; never zombie-reclaim it.
    if status in {"verification", "changes_required", "review_changes_required"}:
        return False, ""
    if status not in {"in_progress", "claimed", "running"}:
        return False, ""
    prov = str(task.get("claimed_by") or task.get("assignee") or "").lower()
    if prov not in _HEADLESS_PROVIDERS:
        return False, ""
    if str(task.get("from_agent") or "") == "inneros_fleet_canary_matrix":
        return False, ""
    if _payload(task).get("synthetic_canary"):
        return False, ""

    # Live IDE lease wins over leftover headless PID / finished_at from a
    # previous spawn attempt. Those leftovers were releasing Cursor claims.
    if is_protected_interactive_claim(task):
        return False, ""

    finished = task.get("headless_execution_finished_at")
    if finished and status in {"in_progress", "claimed", "running"}:
        return True, "headless_finished_status_stuck"
    if finished:
        return False, ""

    pid = int(task.get("headless_execution_pid") or 0)
    if pid and not _pid_alive(pid):
        return True, "dead_headless_pid"
    failed, err = _spawn_failed(task)
    if failed:
        return True, err or "headless_spawn_failed"
    # IDE claims set status=in_progress with no headless PID. Releasing them
    # as "in_progress_without_executor" is what broke the Cursor/Codex queue.
    # Expired interactive leases are recovered by ops_interactive_recovery.
    if _is_interactive_executor(task):
        return False, ""
    if _live_claim(task) and not pid:
        return False, ""
    if status == "in_progress" and not pid and not task.get("headless_execution_started_at"):
        return True, "in_progress_without_executor"
    return False, ""


def repair_headless_zombie(task: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
    tid = str(task.get("task_id") or "")
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    is_z, reason = _is_zombie(task)
    if not is_z:
        return {"ok": True, "task_id": tid, "action": "noop", "reason": "not_zombie"}

    db = mongo_store.get_db()
    prov = str(task.get("claimed_by") or task.get("assignee") or "cursor").lower()
    from inneros_core_runtime import ops_worktree_policy as owp

    repo = owp.resolve_worktree_repo(task, inferred=ior._infer_repo_from_task(task))
    wt = str(task.get("worktree") or task.get("local_worktree") or "").strip()

    action: dict[str, Any] = {
        "task_id": tid,
        "zombie_reason": reason,
        "provider": prov,
        "dry_run": dry_run,
    }

    if dry_run:
        action["would_repo"] = repo
        action["would_worktree"] = bool(wt)
        return {"ok": True, "action": action}

    set_doc: dict[str, Any] = {
        "lifecycle_repair": f"headless_zombie:{reason[:120]}",
        "updated_at": ralfia_time.now_utc_iso(),
    }
    if repo and not str(task.get("repo") or "").strip():
        set_doc["repo"] = repo
        task["repo"] = repo
    if reason in {
        "worktree_required_for_autonomous_antigravity",
        "headless_dispatch_budget_exhausted",
        "in_progress_without_executor",
        "dead_headless_pid",
        "headless_finished_status_stuck",
    }:
        set_doc["headless_dispatch_attempts"] = 0

    if reason in {"worktree_required_for_autonomous_antigravity", "worktree_required"} and repo and not wt:
        from inneros_core_runtime.cursor_ops_runner import _release_claim

        _release_claim(db, tid, reason="zombie_reclaim_for_worktree", details={"repair": reason})
        action["released_claim"] = True
        out = ior.claim_ops_task(prov, task_id=tid, owner_approved=True, owner_actor="lifecycle_repair")
        action["reclaim"] = out
        if out.get("ok"):
            return {"ok": True, "action": action, "repaired": "reclaim_after_repo"}
        return {"ok": False, "action": action, "error": out.get("error") or "reclaim_failed"}

    if reason == "headless_finished_status_stuck":
        hl = task.get("headless_last_result") if isinstance(task.get("headless_last_result"), dict) else {}
        completion_done = bool(
            hl.get("completion_submitted")
            or hl.get("completion_policy_blocked")
            or isinstance(task.get("pending_temporal_completion"), dict)
        )
        if completion_done:
            from inneros_core_runtime import ops_lifecycle as ol

            now = ralfia_time.now_utc_iso()
            db[OPS_TASKS_COL].update_one(
                {"task_id": tid},
                {
                    "$set": {
                        "status": "verification",
                        "lifecycle_repair": "headless_finished_promoted_verification",
                        "updated_at": now,
                    },
                    "$inc": {"revision": 1},
                },
            )
            task2 = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or {}
            replay = (
                ol.replay_pending_temporal_completion(task2)
                if isinstance(task2.get("pending_temporal_completion"), dict)
                else {"ok": True, "skipped": "no_pending"}
            )
            action["promoted"] = "verification"
            action["temporal_replay"] = replay
            return {"ok": True, "action": action, "repaired": "promoted_to_verification"}

    # Generic: release lane + await claim again (owner already authorized stays)
    from inneros_core_runtime.cursor_ops_runner import _release_claim

    _release_claim(db, tid, reason=f"zombie:{reason}", details={"headless_spawn_last": task.get("headless_spawn_last")})
    db[OPS_TASKS_COL].update_one(
        {"task_id": tid},
        {
            "$set": set_doc,
            "$unset": {
                "headless_execution_pid": "",
                "headless_execution_host": "",
                "headless_execution_started_at": "",
                "headless_execution_finished_at": "",
            },
            "$inc": {"revision": 1},
        },
    )
    owner_ok = bool(task.get("owner_authorized_at"))
    if owner_ok and prov in _HEADLESS_PROVIDERS and not _is_interactive_executor(task):
        spawn = None
        try:
            if prov == "antigravity":
                from inneros_core_runtime import antigravity_headless_dispatch as agd

                spawn = agd.spawn_headless_execute(tid, force_retry=True)
            elif prov == "codex":
                from inneros_core_runtime import codex_headless_dispatch as cdx

                spawn = cdx.spawn_headless_execute(tid)
            elif prov == "cursor":
                from inneros_core_runtime import cursor_headless_dispatch as chd

                spawn = chd.spawn_headless_execute(tid, force_retry=True)
            action["respawn"] = spawn
        except Exception as exc:
            action["respawn"] = {"ok": False, "error": str(exc)[:200]}
    if not dry_run:
        try:
            from inneros_core_runtime.ops_remediation_schedule import schedule_ops_remediation

            schedule_ops_remediation(
                tid,
                "headless_zombie",
                delay_seconds=6,
                source="headless_zombie_reconciler",
            )
        except Exception:
            pass
    return {"ok": True, "action": action, "repaired": "released_and_optional_respawn"}


def reconcile_headless_zombies(*, limit: int = 30, dry_run: bool = False) -> dict[str, Any]:
    db = mongo_store.get_db()
    filt = {
        "status": {"$in": ["in_progress", "claimed", "running"]},
        "assignee": {"$in": sorted(_HEADLESS_PROVIDERS)},
    }
    actions: list[dict[str, Any]] = []
    for task in db[OPS_TASKS_COL].find(filt, {"_id": 0}).sort("updated_at", -1).limit(limit):
        is_z, _ = _is_zombie(task)
        if not is_z:
            continue
        actions.append(repair_headless_zombie(task, dry_run=dry_run))
    return {"ok": True, "dry_run": dry_run, "count": len(actions), "actions": actions, "at": ralfia_time.now_utc_iso()}