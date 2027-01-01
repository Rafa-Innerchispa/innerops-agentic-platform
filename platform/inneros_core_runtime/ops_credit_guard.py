"""Stop burning external credits: bounded executor preflight and failure pause."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from inneros_core_runtime import ops_dispatch_policy as odp

_DEFAULT_MAX_BOUNDED_ATTEMPTS = 2
_DEFAULT_MAX_PAID_ATTEMPTS = 1


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def max_bounded_attempts(task: dict[str, Any]) -> int:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    raw = payload.get("max_bounded_attempts") or task.get("max_bounded_attempts")
    if raw is not None:
        try:
            return max(1, min(int(raw), 5))
        except (TypeError, ValueError):
            pass
    if odp.task_forbids_paid_cloud(task):
        return int(os.getenv("INNEROS_LOCAL_MAX_BOUNDED_ATTEMPTS", "1"))
    return int(os.getenv("INNEROS_PAID_MAX_BOUNDED_ATTEMPTS", str(_DEFAULT_MAX_PAID_ATTEMPTS)))


def preflight_bounded_execution(task: dict[str, Any]) -> dict[str, Any]:
    """Fail-closed before any headless model spend."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    pause_until = _parse_iso(str(payload.get("credit_pause_until") or task.get("credit_pause_until") or ""))
    if pause_until and pause_until > _now():
        return {
            "allowed": False,
            "error": "credit_pause_active",
            "credit_pause_until": pause_until.isoformat(),
            "hint": "Revisar evidencia, arreglar binding o hacer claim IDE antes de reintentar automático.",
            "owner_outcome_class": "credit_conservation",
        }
    attempts = int(task.get("bounded_model_attempts") or payload.get("bounded_model_attempts") or 0)
    cap = max_bounded_attempts(task)
    # The cooldown was recorded on failure but never honoured on the way back:
    # once the pause expired the counter still equalled the cap, so a task that
    # failed a single time stayed blocked forever and the "retry after 60 minutes"
    # window meant nothing. An expired pause restores one bounded attempt; the
    # per-window spend ceiling is unchanged, which is what protects the credits.
    cooling_expired = bool(pause_until) and pause_until <= _now()
    if attempts >= cap and not cooling_expired:
        return {
            "allowed": False,
            "error": "bounded_attempt_budget_exhausted",
            "bounded_model_attempts": attempts,
            "max_bounded_attempts": cap,
            "hint": "Sin más intentos headless; abrir IDE o corregir dossier/contexto.",
            "owner_outcome_class": "credit_conservation",
        }
    if attempts >= cap and cooling_expired:
        attempts = 0
    if odp.task_forbids_paid_cloud(task) and odp.requires_ide_handoff_not_headless(task):
        return {
            "allowed": False,
            "error": "local_first_requires_ide_handoff",
            "hint": "Tarea local / sin gasto externo: claim en Antigravity/Cursor, no autopilot headless.",
            "owner_outcome_class": "credit_conservation",
        }
    return {
        "allowed": True,
        "bounded_model_attempts": attempts,
        "max_bounded_attempts": cap,
    }


def pause_patch_after_failure(task: dict[str, Any], *, error_code: str) -> dict[str, Any]:
    """Mongo fields to set when bounded run fails — cooling period before auto retry."""
    from inneros_core_runtime.ops_execution_coherence import is_preflight_no_spend

    payload = dict(task.get("payload") if isinstance(task.get("payload"), dict) else {})
    code = (error_code or "bounded_failed")[:200]
    attempts = int(task.get("bounded_model_attempts") or payload.get("bounded_model_attempts") or 0)
    if not is_preflight_no_spend(code):
        attempts += 1
    payload["bounded_model_attempts"] = attempts
    payload["last_credit_stop_reason"] = code
    payload["do_not_auto_dispatch"] = True
    patch: dict[str, Any] = {
        "bounded_model_attempts": attempts,
        "do_not_auto_dispatch": True,
        "payload": payload,
        "claim_error": code,
    }
    if is_preflight_no_spend(code):
        return patch
    minutes = 30 if odp.task_forbids_paid_cloud(task) else 60
    pause_until = (_now() + timedelta(minutes=minutes)).isoformat()
    payload["credit_pause_until"] = pause_until
    patch["credit_pause_until"] = pause_until
    patch["payload"] = payload
    if attempts >= max_bounded_attempts(task):
        patch["status"] = "blocked"
        patch["claim_error"] = "credit_guard_max_attempts"
    return patch


def antigravity_headless_allowed(task: dict[str, Any], *, innocuous_canary: bool) -> dict[str, Any]:
    """Block subscription bounded executor on local-first complex tasks."""
    if innocuous_canary:
        return {"allowed": True}
    if odp.requires_ide_handoff_not_headless(task):
        return {
            "allowed": False,
            "error": "interactive_handoff_required",
            "owner_outcome_class": "binding_fix",
        }
    if odp.task_forbids_paid_cloud(task):
        return {
            "allowed": False,
            "error": "local_first_no_headless_antigravity",
            "hint": "Sin gasto externo: sesión IDE con get_project_handoff(project_id).",
            "owner_outcome_class": "credit_conservation",
        }
    return {"allowed": True}
