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