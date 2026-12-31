"""Aprobación owner vía push InnerOS (sin Home Assistant)."""

from __future__ import annotations

from typing import Any

from inneros_core_runtime.owner_push_tokens import verify_decision


def apply_owner_push_decision(
    *,
    task_id: str,
    nonce: str,
    decision: str,
    token: str,
    owner_actor: str = "RAFAEL",
    channel: str = "inneros_push",
) -> dict[str, Any]:
    if decision not in {"approve", "cancel"}:
        return {"ok": False, "error": "invalid_decision"}
    if not verify_decision(task_id=task_id, nonce=nonce, decision=decision, token=token):
        return {"ok": False, "error": "invalid_token"}
    from inneros_core_runtime import ops_owner_decision_registry as decisions

    from inneros_core_runtime import owner_push_history as inbox

    if decision == "approve":
        consumed = decisions.consume_decision(
            task_id=task_id, nonce=nonce, decision="approve", channel=channel, owner_actor=owner_actor,
        )
        if not consumed.get("ok"):
            return {
                "ok": False,
                "error": consumed.get("error") or "decision_rejected",
                "decided_by": consumed.get("decided_by"),
            }
    else:
        consumed = decisions.consume_decision(
            task_id=task_id, nonce=nonce, decision="cancel", channel=channel, owner_actor=owner_actor,
        )
        if not consumed.get("ok"):
            return {"ok": False, "error": consumed.get("error") or "decision_rejected"}
        from inneros_core_runtime import cursor_ops_runner as cor
        from inneros_core_runtime.coordination_live import OPS_TASKS_COL
        from raphiia_openai import mongo_store

        task_row = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
        cancelled = cor.cancel_ops_task(
            task_id,
            owner_actor=owner_actor,
            reason="owner_cancel",
            channel=channel,
            known_task=task_row,
        )
        temporal: dict[str, Any] = {"ok": False}
        try:
            from inneros_core_runtime import durable_coordination_spine

            temporal = dict(
                durable_coordination_spine.signal_task_workflow(task_id, "cancel", "owner_rejected_push") or {}
            )
        except Exception as exc:
            temporal = {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:300]}
        try:
            inbox.record_decision(task_id=task_id, decision=decision, channel=channel, ok=True)
        except Exception:
            pass
        return {
            "ok": True,
            "task_id": task_id,
            "decision": "cancel",
            "channel": channel,
            "cancelled": cancelled,
            "temporal": temporal,
        }

    from inneros_core_runtime import execution_binding as eb
    from inneros_core_runtime import interactive_ops_orchestrator as ioo
    from inneros_core_runtime import ops_durable_review_loop as odrl
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    task_row = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or {}
    resume = odrl.owner_approve_resume_same_task(
        task_id,
        owner_actor=owner_actor,
        nonce=nonce,
        channel=channel,
    )
    if resume.get("ok"):
        try:
            inbox.record_decision(task_id=task_id, decision=decision, channel=channel, ok=True)
        except Exception:
            pass
        try:
            from inneros_core_runtime.notifications import inneros_owner_lifecycle as life

            life.notify_lifecycle(
                task_row,
                event="authorized",
                detail="Tarea aprobada — reintento misma OPS.",
                force=True,
            )
        except Exception:
            pass
        return {
            "ok": True,
            "decision_applied": True,
            "task_id": task_id,
            "decision": "approve",
            "channel": channel,
            "durable_review_retry": resume,
            "message": "Misma tarea reanudada (changes_required → in_progress).",
        }
    provider = eb.normalize_provider(task_row.get("assignee") or task_row.get("preferred_provider"))
    try:
        out = ioo.owner_order_execute(
            provider,
            task_id=task_id,
            owner_actor=owner_actor,
            channel=channel,
            owner_approved=True,
        )
    except Exception as exc:
        out = {
            "ok": False,
            "error": "claim_after_approve_failed",
            "detail": f"{type(exc).__name__}: {exc}"[:400],
        }
    ok = bool(out.get("ok"))
    try:
        inbox.record_decision(task_id=task_id, decision=decision, channel=channel, ok=ok)
    except Exception:
        pass
    task_after = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": task_id}, {"_id": 0}) or task_row
    try:
        from inneros_core_runtime.notifications import inneros_owner_lifecycle as life

        if ok:
            from inneros_core_runtime import ops_execution_node_routing as oenr

            stage = str(out.get("stage") or "claimed")
            ev = "authorized_pending_peer" if stage == "authorized_pending_peer" else "claimed"
            detail = oenr.describe_routing(task_after, event=ev)
            life.notify_lifecycle(task_after, event=ev, detail=detail, force=True)
        else:
            err = str(out.get("error") or (out.get("claim") or {}).get("error") or "claim_pendiente")
            life.notify_lifecycle(
                task_after,
                event="authorized_pending_claim",
                detail=f"Autorizada en InnerOS. Claim: {err}",
                force=True,
            )
    except Exception:
        pass
    return {
        "ok": True,
        "decision_applied": True,
        "authorize_ok": ok,
        "task_id": task_id,
        "decision": "approve",
        "channel": channel,
        "authorize": out,
        "message": "Tarea en curso." if ok else "Autorizada; el claim del IDE sigue pendiente en Intel.",
    }