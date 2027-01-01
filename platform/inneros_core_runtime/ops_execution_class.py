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

_STRONG_DELIVERY_MEDIA_MARKERS = (
    "devpost",
    "ffmpeg",
    "playwright",
    "grabación",
    "grabacion",
    "1080p",
    "xtts",
    "narración",
    "narracion",
    "render_episode",
    "innerspark",
    "audiovisual_studio",
)

# Weak markers only count for Antigravity/Gemini media lanes — not for Cursor/Codex coding.
_WEAK_DELIVERY_MEDIA_MARKERS = (
    " mp4",
    "mp4 ",
    "video devpost",
    "video ghostbridge",
    "video para ",
    "video de entrega",
)

_CODING_EXCLUSION_MARKERS = (
    "mcp",
    "pytest",
    "pull request",
    "worktree",
    "inneros-agentic-platform",
    "creatorcore",
    "recuperar contrato",
    "capability_gateway",
    "github.repo",
    "regresión mcp",
    "regresion mcp",
    "integrar producción",
    "integrar produccion",
    "contratos mcp",
    "ops task",
    "temporal",
    "mongo",
)


def task_provider(task: dict[str, Any]) -> str:
    return str(task.get("assignee") or task.get("preferred_provider") or "").strip().lower()


def task_lane(task: dict[str, Any]) -> str:
    return str(task.get("execution_lane") or "").strip().lower()


def _task_text(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    return " ".join(
        str(task.get(k) or "")
        for k in ("title", "objective", "correlation_id")
    ) + " " + str(payload.get("intent") or "")


def is_explicit_coding_task(task: dict[str, Any]) -> bool:
    """IDE coding work — must not inherit Antigravity media admission from stray keywords."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if str(payload.get("admission_profile_override") or "").strip().lower() == "coding":
        return True
    if str(payload.get("execution_profile") or "").strip().lower() == "coding":
        return True
    tclass = str(task.get("task_class") or "").strip().lower()
    if tclass in {"coding", "implementation"}:
        return True
    prov = task_provider(task)
    lane = task_lane(task)
    if prov in {"cursor", "codex"} and tclass in {"coding", "implementation"}:
        return True
    if lane in {"cursor_interactive", "codex_interactive"} and tclass in {"coding", "implementation"}:
        return True
    text = _task_text(task).lower()
    if prov in _SPEND_IDE_PROVIDERS and any(m in text for m in _CODING_EXCLUSION_MARKERS):
        return True
    if re.search(r"github\.com/|Rafa-Innerchispa/", text, re.I) and any(
        w in text
        for w in (
            "implement",
            "implementar",
            "fix ",
            "arreglar",
            "patch",
            "refactor",
            "recuperar",
            "integrar",
        )
    ):
        return True
    return False


_PRODUCT_CODING_EMAIL_KEYWORD_MARKERS = (
    "health os",
    "health-os",
    "inneros health",
    "product core",
    "importador documental",
    "bóveda cifrada",
    "boveda cifrada",
    "dashboard cronolog",
)


def preserves_product_coding_despite_email_keywords(task: dict[str, Any], haystack: str) -> bool:
    """Coding/product orders that mention Outlook/email must not become email_ops_backlog."""
    low = (haystack or "").lower()
    corr = str(task.get("correlation_id") or "").lower()
    if corr.startswith("email:"):
        return False
    adm = str(task.get("admission_normalized") or "")
    if adm.startswith("agentic_coding"):
        return True
    project = str(task.get("project_id") or "").lower()
    if project in {"health-os", "inneros-coordination"}:
        return True
    if any(m in low for m in _PRODUCT_CODING_EMAIL_KEYWORD_MARKERS):
        return True
    tclass = str(task.get("task_class") or "").lower()
    if tclass in {"coding", "implementation"} and corr.startswith(("msg_", "ops_", "coordination:")):
        return True
    if is_explicit_coding_task(task) and corr.startswith(("msg_", "ops_", "coordination:")):
        return True
    return False


def is_agentic_spend_task(task: dict[str, Any]) -> bool:
    lane = task_lane(task)
    if lane in _AGENTIC_LANES:
        return True
    return task_provider(task) in _SPEND_IDE_PROVIDERS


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


def _strong_delivery_media_markers(text: str) -> bool:
    low = text.lower()
    return any(m in low for m in _STRONG_DELIVERY_MEDIA_MARKERS)


def _weak_delivery_media_markers(text: str) -> bool:
    low = text.lower()
    return any(m in low for m in _WEAK_DELIVERY_MEDIA_MARKERS)


def is_delivery_media_task(task: dict[str, Any]) -> bool:
    """True only for Antigravity-style media deliverables — not platform/coding OPS with 'video' in prose."""
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    forced = str(payload.get("execution_profile") or "").strip().lower()
    if forced == "coding":
        return False
    if forced == "delivery_media":
        if is_explicit_coding_task(task) and task_provider(task) in {"cursor", "codex"}:
            return False
        return True

    deliverable = str(payload.get("deliverable_type") or "").strip().lower()
    if deliverable in {"mp4", "video", "studio_render", "episode_render"}:
        return True

    text = _task_text(task)
    prov = task_provider(task)

    if is_explicit_coding_task(task):
        # CreatorCore/MCP/cursor: never classify as media from keywords alone.
        if prov in {"antigravity", "gemini"} and _strong_delivery_media_markers(text):
            return True
        return False

    if _strong_delivery_media_markers(text):
        return True
    if prov in {"antigravity", "gemini"} and _weak_delivery_media_markers(text):
        return True
    # Legacy: Antigravity lane + repo ghostbridge/devpost naming without coding exclusion
    if prov == "antigravity" and "ghostbridge" in text.lower() and "video" in text.lower():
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