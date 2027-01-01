"""AG-61 Ops Remediation — scan non-terminal / recoverable failures and apply safe auto-repair.

Runs on Intel (primary) on a systemd timer. Local-first: rule engine, no LLM spend.
"""

from __future__ import annotations

import json
import os
import socket
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from inneros_core_runtime.coordination_live import OPS_TASKS_COL
from inneros_core_runtime import ops_lifecycle as ol
from raphiia_openai import mongo_store, ralfia_time

AGENT_ID = "AG-61_OPS_REMEDIATION"
ACTOR = "ops_remediation_agent"

TERMINAL = frozenset(
    {
        "completed",
        "done",
        "cancelled",
        "canceled",
        "superseded",
        "archived",
    }
)
REMEDIATE_STATUSES = frozenset({"failed", "blocked", "verification", "partial", "pending_human_review"})
REVIEW_REDISPATCH_STATUSES = frozenset({"changes_required", "in_progress"})
_MAX_REVIEW_REDISPATCH_GENERATION = 3

_GATE_MARKERS = ("execution_node_mismatch", "execution_node_mismatch_fail_closed")
_BINDING_MARKERS = ("blocked_execution_not_wired",)
_HUMAN_ONLY = (
    "human_required",
    "approval_required",
    "do_not_retry",
    "no_retry",
    "owner_action",
    "credit_conservation",
)


def _max_attempts() -> int:
    try:
        return max(1, int(os.getenv("OPS_REMEDIATION_MAX_ATTEMPTS", "3")))
    except ValueError:
        return 3


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_ts(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _task_blob(task: dict[str, Any]) -> str:
    ev = task.get("evidence") if isinstance(task.get("evidence"), dict) else {}
    cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    agent = task.get("candidate_agent_result") if isinstance(task.get("candidate_agent_result"), dict) else {}
    parts = [
        str(task.get("blocker") or ""),
        str(task.get("claim_error") or ""),
        str(task.get("completion_gate_error") or ""),
        str(task.get("verification_error") or ""),
        str(task.get("temporal_gate_error") or ""),
        str(task.get("owner_outcome_class") or ""),
        json.dumps(ev, default=str)[:4000],
        json.dumps(cand, default=str)[:4000],
        json.dumps(agent, default=str)[:2000],
    ]
    return " ".join(parts).lower()


def _has_salvageable_work(task: dict[str, Any]) -> bool:
    cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    agent = task.get("candidate_agent_result") if isinstance(task.get("candidate_agent_result"), dict) else {}
    merged = {**agent, **cand}
    if str(merged.get("commit_sha") or "").strip():
        return True
    tr = merged.get("test_results") if isinstance(merged.get("test_results"), dict) else {}
    if tr.get("ok") is True or tr.get("exit_code") == 0:
        return True
    pd = merged.get("phased_delivery") if isinstance(merged.get("phased_delivery"), dict) else {}
    if pd.get("salvageable") and int(pd.get("passed_count") or 0) > 0:
        return True
    if int(merged.get("objective_files_count") or 0) > 0:
        return True
    notes = str(merged.get("notes") or task.get("headless_last_result") or "")
    return "capability_runtime" in notes.lower() or "probe" in str(task.get("title") or "").lower()


def _human_gate(task: dict[str, Any]) -> str | None:
    blob = _task_blob(task)
    if any(m in blob for m in _HUMAN_ONLY):
        return "human_or_credit_required"
    if task.get("do_not_auto_dispatch") is True:
        return "do_not_auto_dispatch"
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if payload.get("remediation_forbidden") is True:
        return "remediation_forbidden"
    return None


def _classify_review_redispatch(task: dict[str, Any]) -> str | None:
    """AG-61 redispatch after AG-62 CHANGES_REQUIRED — AG-62 never spawns Cursor."""
    status = str(task.get("status") or "").lower()
    if status not in REVIEW_REDISPATCH_STATUSES:
        return None
    verdict = str(task.get("review_verdict") or "").upper()
    if verdict not in {"CHANGES_REQUIRED", "RETRY_AUTHORIZED"}:
        return None
    if not task.get("owner_authorized_at"):
        return None
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if not payload.get("review_cycle_active"):
        return None
    gen = int(task.get("review_retry_generation") or 0)
    if gen >= _MAX_REVIEW_REDISPATCH_GENERATION:
        return None
    pid = int(task.get("headless_execution_pid") or 0)
    if pid > 0:
        try:
            from inneros_core_runtime import ops_headless_zombie_reconciler as ohz

            if ohz._pid_alive(pid):  # noqa: SLF001
                return None
        except Exception:
            return None
    if verdict == "RETRY_AUTHORIZED" and status in {"claimed", "in_progress", "running"}:
        if task.get("headless_execution_started_at"):
            return None
        return "review_redispatch"
    if status == "changes_required" and verdict == "CHANGES_REQUIRED":
        return "review_redispatch"
    if status == "in_progress" and verdict == "CHANGES_REQUIRED":
        return "review_redispatch"
    return None


def classify_remediation(task: dict[str, Any]) -> str | None:
    """Return remediation action key or None."""
    tid = str(task.get("task_id") or "")
    if not tid or ol.is_protected_live_canary(tid):
        return None
    if _human_gate(task):
        return None
    review_action = _classify_review_redispatch(task)
    if review_action:
        return review_action
    attempts = int(task.get("remediation_attempts") or 0)
    if attempts >= _max_attempts():
        return None
    status = str(task.get("status") or "").lower()
    if status not in REMEDIATE_STATUSES:
        return None

    if isinstance(task.get("pending_temporal_completion"), dict):
        return "replay_temporal"

    blob = _task_blob(task)

    if any(m in blob for m in _BINDING_MARKERS) and str(task.get("status") or "").lower() in {
        "failed",
        "blocked",
    }:
        if task.get("owner_authorized_at") and task.get("claim_token"):
            return "binding_respawn"

    if _has_salvageable_work(task) and (
        any(m in blob for m in _GATE_MARKERS)
        or "execution_node_mismatch" in blob
        or str(task.get("verification_error") or "").startswith("execution_node_mismatch")
    ):
        return "gate_replay"

    if status == "verification" and not ol._candidate_evidence_indicates_failure(  # noqa: SLF001
        task.get("candidate_evidence") or {},
        task.get("candidate_agent_result") or {},
    ):
        return "verification_autofinish"

    try:
        from inneros_core_runtime import external_repair_agent as era

        prov = str(task.get("assignee") or task.get("preferred_provider") or "codex").lower()
        runs = era._runs_by_task(prov, [tid], limit=20).get(tid, [])  # noqa: SLF001
        bucket = era.classify_nonterminal_task(task, runs).get("bucket")
        if bucket == "TERMINAL_PENDING_EVIDENCE":
            return "close_from_durable_run"
    except Exception:
        pass

    return None


def _record_attempt(db: Any, task_id: str, action: str, result: dict[str, Any]) -> None:
    now = ralfia_time.now_utc_iso()
    entry = {
        "at": now,
        "action": action,
        "ok": bool(result.get("ok")),
        "detail": {k: result[k] for k in list(result)[:12] if k not in {"evidence", "task"}},
    }
    db[OPS_TASKS_COL].update_one(
        {"task_id": task_id},
        {
            "$inc": {"remediation_attempts": 1},
            "$set": {"remediation_last_at": now, "remediation_last_action": action},
            "$push": {"remediation_journal": {"$each": [entry], "$slice": -20}},
        },
    )


def _gate_replay(task: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    from inneros_core_runtime import ops_coordination_evidence_routing as ocer
    from inneros_core_runtime import ops_global_completion_gate as ogcg

    tid = str(task.get("task_id") or "")
    claim = str(task.get("claim_token") or "").strip()
    if not claim:
        return {"ok": False, "skipped": "missing_claim_token", "task_id": tid}

    cand_ev = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    agent = task.get("candidate_agent_result") if isinstance(task.get("candidate_agent_result"), dict) else {}
    merged_agent: dict[str, Any] = {**agent, **cand_ev}

    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    envelope = {**payload, **task}
    envelope.setdefault("task_class", task.get("task_class") or "coding")
    normalized = ocer.normalize_agent_result_for_gate(envelope, merged_agent)

    if dry_run:
        node_err = ocer.node_mismatch_blocks_completion(task, normalized)
        return {
            "ok": node_err is None,
            "dry_run": True,
            "would": "resubmit_completion",
            "task_id": tid,
            "node_mismatch": node_err,
        }

    denials = ogcg.shared_pre_temporal_denials(task, normalized)
    if denials:
        return {"ok": False, "skipped": "gate_still_denied", "reasons": denials, "task_id": tid}

    status = str(task.get("status") or "").lower()
    if status == "failed":
        mongo_store.get_db()[OPS_TASKS_COL].update_one(
            {"task_id": tid, "claim_token": claim},
            {"$set": {"status": "verification", "updated_at": ralfia_time.now_utc_iso()}, "$inc": {"revision": 1}},
        )

    signal = str(task.get("completion_signal") or "cursor_execution_complete")
    return ol.submit_completion_with_temporal_fallback(
        tid,
        claim_token=claim,
        status="completed",
        evidence=cand_ev or normalized,
        agent_result=normalized,
        actor=ACTOR,
        signal_name=signal,
    )


def _apply_action(task: dict[str, Any], action: str, *, dry_run: bool) -> dict[str, Any]:
    tid = str(task.get("task_id") or "")
    if action == "replay_temporal":
        if dry_run:
            return {"ok": True, "dry_run": True, "would": "replay_temporal", "task_id": tid}
        return ol.replay_pending_temporal_completion(task)

    if action == "binding_respawn":
        from inneros_core_runtime import ops_headless_binding_retry as ohbr

        if dry_run:
            return {"ok": True, "dry_run": True, "would": "binding_respawn", "task_id": tid}
        return ohbr.reopen_and_respawn_headless(tid)

    if action == "gate_replay":
        return _gate_replay(task, dry_run=dry_run)

    if action == "verification_autofinish":
        from inneros_core_runtime import ops_verification_autofinish as ova

        if dry_run:
            return {"ok": True, "dry_run": True, "would": "verification_autofinish", "task_id": tid}
        out = ova.try_finish_verification_task(task_id=tid, provider=str(task.get("assignee") or ""))
        return out if out is not None else {"ok": False, "skipped": "not_readonly_verification", "task_id": tid}

    if action == "close_from_durable_run":
        from inneros_core_runtime import external_repair_agent as era

        prov = str(task.get("assignee") or task.get("preferred_provider") or "codex").lower()
        if dry_run:
            return {"ok": True, "dry_run": True, "would": "close_from_durable_run", "task_id": tid}
        return era.reconcile_completed_runs_to_tasks(prov, limit=5, dry_run=False)

    if action == "review_redispatch":
        if dry_run:
            return {"ok": True, "dry_run": True, "would": "review_redispatch", "task_id": tid}
        return _review_redispatch(task)

    return {"ok": False, "skipped": "unknown_action", "action": action, "task_id": tid}


def _admission_repair_skipped(task: dict[str, Any]) -> bool:
    """Dev Swarm admission repair is owned by ops_0acba9c44dba — do not duplicate here."""
    prov = str(task.get("assignee") or task.get("preferred_provider") or "").lower()
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if prov == "dev_swarm":
        return True
    if payload.get("dev_swarm_plan") or payload.get("dev_swarm_rescue"):
        return True
    if str(payload.get("admission_repair_owner") or "").strip() == "ops_0acba9c44dba":
        return True
    return False


def _review_redispatch(task: dict[str, Any]) -> dict[str, Any]:
    """Same task_id: refresh executor context, unlock dispatch, authorize headless respawn."""
    from inneros_core_runtime import agent_context_bootstrap as acb
    from inneros_core_runtime import ops_deploy_execution_pause as odep
    from inneros_core_runtime import ops_task_admission as ota
    from inneros_core_runtime import ops_task_review_cycle as otrc

    tid = str(task.get("task_id") or "")
    db = mongo_store.get_db()
    live = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or task
    repair = None
    admission_skipped = _admission_repair_skipped(live)
    if not admission_skipped:
        repair = ota.repair_misclassified_task(live)
        if repair:
            db[OPS_TASKS_COL].update_one({"task_id": tid}, {"$set": repair, "$inc": {"revision": 1}})
            live = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0}) or live
    context_refresh = acb.refresh_ops_task_context(live, reason="review_redispatch")
    unlock = odep.unlock_owner_autonomous_dispatch(tid)
    out = otrc.authorize_review_continue(
        tid,
        actor="AG-61",
        scope="remediation_only",
        spawn_headless=True,
    )
    return {
        "ok": bool(out.get("ok")),
        "task_id": tid,
        "action": "review_redispatch",
        "admission_repair": repair,
        "admission_repair_skipped": admission_skipped,
        "context_refresh": context_refresh,
        "dispatch_unlock": unlock,
        "authorize": out,
    }


def _lifecycle_bundle(*, dry_run: bool, limit: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        from inneros_core_runtime.ops_lifecycle_reconciler import reconcile_ops_lifecycle

        if dry_run:
            out["lifecycle"] = {"ok": True, "dry_run": True, "skipped": "lifecycle_mutates"}
        else:
            out["lifecycle"] = reconcile_ops_lifecycle(limit=limit)
    except Exception as exc:
        out["lifecycle"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from inneros_core_runtime import ops_interactive_recovery as oir

        if dry_run:
            out["orphan_interactive"] = {"ok": True, "dry_run": True}
            out["expired_lease"] = {"ok": True, "dry_run": True}
        else:
            out["orphan_interactive"] = oir.recover_orphan_interactive_ops_tasks(limit=limit)
            out["expired_lease"] = oir.recover_expired_lease_interactive_ops_tasks(limit=limit)
    except Exception as exc:
        out["interactive_recovery_error"] = str(exc)[:200]
    return out


def _provider_reconcile(*, dry_run: bool, limit: int, auto_claim: bool) -> dict[str, Any]:
    from inneros_core_runtime import external_repair_agent as era

    providers = os.getenv("OPS_REMEDIATION_PROVIDERS", "cursor,codex,antigravity").split(",")
    rows: dict[str, Any] = {}
    for raw in providers:
        prov = raw.strip().lower()
        if not prov:
            continue
        try:
            rows[prov] = era.external_repair_agent_reconcile(
                provider=prov,
                auto_claim=auto_claim,
                limit=limit,
                dry_run=dry_run,
            )
        except Exception as exc:
            rows[prov] = {"ok": False, "error": str(exc)[:200]}
    return rows


def drain_remediation_queue(*, limit: int = 15, dry_run: bool = False) -> dict[str, Any]:
    """Process event-queue (`remediation_due_at`) only — fast path."""
    from inneros_core_runtime.ops_remediation_schedule import (
        clear_remediation_due,
        list_due_task_ids,
        schedule_ops_remediation,
    )

    db = mongo_store.get_db()
    due_ids = list_due_task_ids(limit=limit)
    actions: list[dict[str, Any]] = []
    action_counts: Counter[str] = Counter()
    for tid in due_ids:
        task = db[OPS_TASKS_COL].find_one({"task_id": tid}, {"_id": 0})
        if not task:
            if not dry_run:
                clear_remediation_due(tid)
            continue
        action = classify_remediation(task)
        if not action:
            if not dry_run:
                clear_remediation_due(tid)
            continue
        result = _apply_action(task, action, dry_run=dry_run)
        row = {
            "task_id": tid,
            "action": action,
            "queued_reason": task.get("remediation_reason"),
            "status_before": task.get("status"),
            **result,
        }
        actions.append(row)
        action_counts[action] += 1
        if dry_run:
            continue
        attempts = int(task.get("remediation_attempts") or 0)
        if result.get("ok"):
            clear_remediation_due(tid)
            _record_attempt(db, tid, action, result)
        else:
            delay = min(600, 15 + 30 * (attempts + 1))
            schedule_ops_remediation(
                tid,
                str(task.get("remediation_reason") or "manual"),
                delay_seconds=delay,
                source="drain_backoff",
            )
    return {
        "ok": True,
        "mode": "queue_drain",
        "due_count": len(due_ids),
        "actions": actions,
        "action_counts": dict(action_counts),
    }


def remediate_ops_tasks(
    *,
    limit: int = 25,
    dry_run: bool = False,
    safety_net: bool = True,
) -> dict[str, Any]:
    """Queue drain first; optional full hygiene sweep (safety net)."""
    queue_report = drain_remediation_queue(limit=min(limit, 20), dry_run=dry_run)
    if not safety_net:
        payload = {
            **queue_report,
            "agent_id": AGENT_ID,
            "node": socket.gethostname(),
            "dry_run": dry_run,
            "safety_net": False,
            "at": ralfia_time.now_utc_iso(),
        }
        mongo_store.upsert_coordination_state(
            key=f"ops_remediation_agent:{socket.gethostname()}",
            data=payload,
        )
        return payload

    auto_claim = _bool_env("OPS_REMEDIATION_AUTO_CLAIM_IDE", False)
    bundle = _lifecycle_bundle(dry_run=dry_run, limit=limit)
    providers = _provider_reconcile(dry_run=dry_run, limit=limit, auto_claim=auto_claim)

    db = mongo_store.get_db()
    cutoff = datetime.now(timezone.utc) - timedelta(days=21)
    query = {
        "status": {"$in": sorted(REMEDIATE_STATUSES)},
        "$or": [
            {"updated_at": {"$gte": cutoff.isoformat()}},
            {"remediation_attempts": {"$exists": True}},
        ],
    }
    tasks = list(
        db[OPS_TASKS_COL]
        .find(query, {"_id": 0})
        .sort("updated_at", -1)
        .limit(max(5, min(int(limit or 25), 80)))
    )

    actions: list[dict[str, Any]] = []
    action_counts: Counter[str] = Counter()
    for task in tasks:
        action = classify_remediation(task)
        if not action:
            continue
        result = _apply_action(task, action, dry_run=dry_run)
        row = {
            "task_id": task.get("task_id"),
            "action": action,
            "status_before": task.get("status"),
            **result,
        }
        actions.append(row)
        action_counts[action] += 1
        if not dry_run and result.get("ok"):
            _record_attempt(db, str(task.get("task_id") or ""), action, result)

    payload = {
        "ok": True,
        "agent_id": AGENT_ID,
        "node": socket.gethostname(),
        "dry_run": dry_run,
        "safety_net": True,
        "auto_claim_ide": auto_claim,
        "queue_drain": queue_report,
        "scanned": len(tasks),
        "actions": actions,
        "action_counts": dict(action_counts),
        "lifecycle_bundle": bundle,
        "provider_reconcile": providers,
        "at": ralfia_time.now_utc_iso(),
    }
    mongo_store.upsert_coordination_state(key=f"ops_remediation_agent:{socket.gethostname()}", data=payload)
    return payload


def write_evidence(report: dict[str, Any]) -> str:
    root = Path(os.getenv("INNEROS_PLATFORM_ROOT", "")).expanduser()
    if not root or not root.is_dir():
        root = Path(__file__).resolve().parents[2]
    ev_dir = root / "var" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = ev_dir / f"ops_remediation_{stamp}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return str(path)