"""Infer execution profile so admission/verify match owner intent (not keyword accidents)."""

from __future__ import annotations

import re
from typing import Any

_SPEND_IDE_PROVIDERS = frozenset({"cursor", "codex", "antigravity", "gemini", "chatgpt"})
_AGENTIC_LANES = frozenset(
    {
        "cursor_interactive",
        "codex_interactive",
        "antigravity_interactive",
        "gemini_interactive",
        "chatgpt_interactive",
        "manual_interactive",
    }
)


def is_agentic_spend_task(task: dict[str, Any]) -> bool:
    lane = str(task.get("execution_lane") or "").strip().lower()
    if lane in _AGENTIC_LANES:
        return True
    prov = str(task.get("assignee") or task.get("preferred_provider") or "").strip().lower()
    return prov in _SPEND_IDE_PROVIDERS


def is_queue_e2e_canary(task: dict[str, Any]) -> bool:
    title = str(task.get("title") or "").lower()
    corr = str(task.get("correlation_id") or "").lower()
    obj = str(task.get("objective") or "").lower()
    tclass = str(task.get("task_class") or "").lower()
    if title.startswith("[e2e/") or title.startswith("[e2e ") or "e2e-queue-canary" in corr:
        return True
    if tclass == "verification" and any(m in obj for m in ("canario", "canary", "cola ops", "queue")):
        return True
    return False


def is_delivery_media_task(task: dict[str, Any]) -> bool:
    text = " ".join(
        str(task.get(k) or "") for k in ("title", "objective", "correlation_id")
    ).lower()
    if any(
        m in text
        for m in (
            "devpost",
            "ffmpeg",
            "playwright",
            "grabación",
            "grabacion",
            "1080p",
            "video ",
            "mp4",
            "xtts",
            "narración",
        )
    ):
        return True
    return False


def is_home_assistant_control(task: dict[str, Any]) -> bool:
    """True only for HA/GhostBridge home control — not GitHub coding on ghostbridge repo."""
    text = " ".join(str(task.get(k) or "") for k in ("title", "objective")).lower()
    if any(m in text for m in ("home assistant", "enciende", "apaga", "luces", "luz ", "kasa", "broadlink")):
        return True
    if "ghostbridge" in text and any(
        m in text for m in ("encender", "apagar", "luces", "home assistant", "sin github", "sin commit")
    ):
        return True
    return False