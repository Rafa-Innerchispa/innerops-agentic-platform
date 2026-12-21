"""Resumen legible para el owner al cerrar una OPS (móvil / ntfy / WhatsApp)."""

from __future__ import annotations

from typing import Any

_OWNER_ACTION_MARKERS = (
    "owner_human_action",
    "consumer_iam",
    "blocked_iam",
    "iam admin",
    "sesión iam",
    "owner_budget",
    "approval_id",
    "no admin",
)
_PIPELINE_MARKERS = (
    "bounded_run_failed",
    "worktree_required",
    "pytest",
    "file or directory not found",
    "no module named pytest",
    "text_only_headless",
    "admission",
)
_BINDING_MARKERS = (
    "binding_block",
    "non_allowlisted",
    "repo_required",
    "worktree path",
    "command_not_allowlisted",
    "worktree_missing",
)


def _walk_evidence(task: dict[str, Any]) -> dict[str, Any]:
    ev = task.get("evidence") if isinstance(task.get("evidence"), dict) else {}
    cand = task.get("candidate_evidence") if isinstance(task.get("candidate_evidence"), dict) else {}
    agent = ev.get("agent_result") if isinstance(ev.get("agent_result"), dict) else {}
    nested = agent.get("evidence") if isinstance(agent.get("evidence"), dict) else {}
    return {**cand, **nested, **ev, **agent}


def classify_terminal(task: dict[str, Any]) -> str:
    status = str(task.get("status") or "").lower()
    blob = " ".join(
        str(task.get(k) or "") for k in ("blocker", "title", "objective")
    ).lower()
    ev = _walk_evidence(task)
    for key in ("owner_human_action_required", "owner_human_action", "human_action_required"):
        if str(ev.get(key) or "").strip():
            return "owner_action_required"
    if ev.get("consumer_iam_readiness") or "consumer_iam" in blob:
        return "owner_action_required"
    br = str(ev.get("blocked_reason") or ev.get("error") or task.get("blocker") or "").lower()
    notes = str(ev.get("notes") or "").lower()
    tests = ev.get("test_results") if isinstance(ev.get("test_results"), dict) else {}
    stderr = str(tests.get("stderr") or "").lower()
    combined = " ".join((blob, br, notes, stderr))
    if status == "partial":
        return "partial_success"
    if status == "completed" or status == "done":
        return "completed_ok"
    if any(m in combined for m in _OWNER_ACTION_MARKERS):
        return "owner_action_required"
    if any(m in combined for m in _BINDING_MARKERS):
        return "binding_fix"
    if any(m in combined for m in _PIPELINE_MARKERS):
        return "pipeline_retry"
    if status == "blocked":
        return "owner_action_required"
    return "unknown_failure"


def owner_next_action(task: dict[str, Any], *, outcome_class: str | None = None) -> str:
    oc = outcome_class or classify_terminal(task)
    ev = _walk_evidence(task)
    explicit = str(
        ev.get("owner_human_action_required")
        or ev.get("owner_next_action")
        or task.get("owner_next_action")
        or ""
    ).strip()
    if explicit:
        return explicit[:500]
    if oc == "owner_action_required":
        human = ev.get("consumer_iam_readiness")
        if isinstance(human, dict) and human.get("status") == "BLOCKED_IAM":
            return (
                "Falta rol/policy IAM del consumidor MSP en AWS. "
                "Abre owner-ops con el task_id o pide a ChatGPT el paso IAM exacto."
            )
        return "Revisar en InnerOS Push el enlace owner-ops; suele ser IAM, presupuesto o aprobación adicional."
    if oc == "pipeline_retry":
        return "Error del pipeline (verify/worktree). Tras desplegar fix en platform, re-ejecutar recovery o nueva OPS."
    if oc == "binding_fix":
        blob = " ".join(str(task.get(k) or "") for k in ("blocker", "title", "objective")).lower()
        notes = str(ev.get("notes") or "").lower()
        if "command_not_allowlisted" in blob or "command_not_allowlisted" in notes:
            return (
                "Comando de verificación fuera de allowlist del plano local. "
                "Después de actualizar platform, reintentar la OPS o pedir bounded verify acotado."
            )
        return "Repo o binding incorrecto. Ajustar la orden (repo InnerChispa) o binding en create_ops_task."
    if oc == "partial_success":
        pd = ev.get("phased_delivery") if isinstance(ev.get("phased_delivery"), dict) else {}
        pending = [p for p in (pd.get("phases") or []) if p.get("status") in {"pending", "failed"}]
        names = ", ".join(str(p.get("phase")) for p in pending[:4])
        return (
            "Entrega parcial aceptada: el trabajo verificable se conservó (worktree/commit/verify). "
            f"Fases pendientes: {names or 'ver phased_delivery en owner-ops'}."
        )
    if oc == "completed_ok":
        return "Nada pendiente de tu parte."
    return "Abrir owner-ops con el task_id para ver evidencia y correlación con ChatGPT."


def owner_blocker_line(task: dict[str, Any], *, outcome_class: str | None = None) -> str:
    oc = outcome_class or classify_terminal(task)
    ev = _walk_evidence(task)
    tests = ev.get("test_results") if isinstance(ev.get("test_results"), dict) else {}
    br = str(
        task.get("blocker")
        or ev.get("blocked_reason")
        or ev.get("error")
        or ev.get("notes")
        or tests.get("stderr")
        or ""
    ).strip()
    labels = {
        "owner_action_required": "No completada — requiere acción tuya (política/IAM/aprobación)",
        "pipeline_retry": "Falló el ejecutor — el sistema puede reintentar tras fix",
        "binding_fix": "Falló la admisión — revisar repo/campos de la orden",
        "unknown_failure": "Terminó sin éxito — revisar evidencia",
        "completed_ok": "Completada",
        "partial_success": "Parcial — se conservó trabajo verificable",
    }
    headline = labels.get(oc, labels["unknown_failure"])
    if br:
        return f"{headline}\nCausa técnica: {br[:320]}"
    return headline


def lifecycle_event_key(task: dict[str, Any]) -> str:
    """Map Mongo status + class → ntfy event for clearer mobile copy."""
    status = str(task.get("status") or "").lower()
    oc = classify_terminal(task)
    if status in {"completed", "done", "verification"}:
        return "completed" if status != "verification" else "verification"
    if oc == "owner_action_required":
        return "blocked_owner_action"
    if oc == "pipeline_retry":
        return "failed_pipeline"
    if status == "blocked":
        return "blocked"
    if status == "failed":
        return "failed"
    if status == "partial":
        return "partial"
    return status or "update"


def terminal_detail_block(task: dict[str, Any]) -> str:
    oc = classify_terminal(task)
    return "\n".join(
        [
            owner_blocker_line(task, outcome_class=oc),
            f"Siguiente paso: {owner_next_action(task, outcome_class=oc)}",
            f"Clasificación: {oc}",
        ]
    )


def mongo_terminal_fields(task: dict[str, Any], evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    merged = {**(task or {}), "evidence": {**_walk_evidence(task), **(evidence or {})}}
    oc = classify_terminal(merged)
    return {
        "owner_outcome_class": oc,
        "owner_next_action": owner_next_action(merged, outcome_class=oc),
        "blocker": owner_blocker_line(merged, outcome_class=oc)[:500],
    }