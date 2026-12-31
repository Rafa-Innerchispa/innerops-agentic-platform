"""Pinned interactive model validation (Cursor/Codex/Antigravity)."""

from __future__ import annotations

from typing import Any

# Admission repair may set these on local-first orders; headless still runs the pinned IDE model.
LOCAL_HANDOFF_MODEL_LABELS = frozenset(
    {
        "local-first-handoff",
        "local-first",
        "local_first_handoff",
    }
)


def is_local_handoff_model_label(model: str) -> bool:
    return (model or "").strip().lower() in LOCAL_HANDOFF_MODEL_LABELS


def record_requested_vs_effective(
    *,
    requested: str,
    effective: str,
    owner_ack_mismatch: bool = False,
) -> dict[str, Any]:
    """Refuse silent model substitution. Owner must ack a mismatch."""
    req = (requested or "").strip()
    eff = (effective or "").strip()
    if req and is_local_handoff_model_label(req):
        return {"ok": True, "requested_model": req, "effective_model": eff, "matched": True, "local_handoff": True}
    if req and eff and req != eff and not owner_ack_mismatch:
        return {
            "ok": False,
            "error": "model_mismatch_no_silent_fallback",
            "requested_model": req,
            "effective_model": eff,
        }
    return {
        "ok": True,
        "requested_model": req,
        "effective_model": eff,
        "matched": (not req) or req == eff,
    }


def validate_pinned_model_fields(*, expected: str, task: dict[str, Any] | None) -> dict[str, Any] | None:
    pin = (expected or "").strip()
    if not pin:
        return {"ok": False, "error": "pinned_model_unset"}
    for field in ("preferred_model", "effective_model"):
        val = str((task or {}).get(field) or "").strip()
        if not val:
            continue
        if is_local_handoff_model_label(val):
            continue
        if val != pin:
            return {"ok": False, "error": "model_not_pinned", "expected": pin, "got": val}
    return None