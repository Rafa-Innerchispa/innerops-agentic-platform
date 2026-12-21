"""Cuándo una OPS necesita worktree/repo — evita falsos positivos en títulos [Competencia/…]."""

from __future__ import annotations

import re
from typing import Any

# Segmentos de título tipo [Home/Owner/PWA] — metadata de carril, no owner/repo GitHub.
_LANE_TITLE_SEGMENTS = frozenset(
    {
        "competencia",
        "carril",
        "correo",
        "correo",
        "fleet",
        "canary",
        "externo",
        "home",
        "owner",
        "dot",
        "pwa",
        "nl",
        "intel",
        "amd",
        "antigravity",
        "cursor",
        "codex",
        "gemini",
        "ralfia",
        "chatgpt",
    }
)

# Owners que nunca son organizaciones GitHub reales en inferencia.
_FALSE_REPO_OWNERS = frozenset(
    {
        "competencia",
        "carril",
        "correo",
        "fleet",
        "canary",
        "externo",
        "home",
        "owner",
        "dot",
        "mensajes",
        "tareas",
        "ramas",
        "archivos",
        "datos",
    }
)


def _payload(task: dict[str, Any]) -> dict[str, Any]:
    p = task.get("payload")
    return p if isinstance(p, dict) else {}


def title_is_lane_metadata(title: str) -> bool:
    """True si el prefijo entre corchetes describe carril/categoría, no un repo."""
    m = re.match(r"^\[([^\]]+)\]", (title or "").strip())
    if not m:
        return False
    parts = [p.strip().lower() for p in m.group(1).split("/") if p.strip()]
    if not parts:
        return False
    return all(p in _LANE_TITLE_SEGMENTS for p in parts)


def is_false_repo_slug(repo: str) -> bool:
    raw = (repo or "").strip()
    if not raw or "/" not in raw:
        return False
    owner = raw.split("/", 1)[0].strip().lower()
    return owner in _FALSE_REPO_OWNERS


def worktree_explicitly_optional(task: dict[str, Any]) -> bool:
    p = _payload(task)
    if p.get("repo_optional") is True:
        return True
    if str(p.get("capability_plane") or "").strip() in {"github_mcp", "device_fabric", "capability_runtime"}:
        return True
    if str(task.get("execution_lane") or "").strip().lower() == "capability_runtime":
        return True
    wtr = p.get("worktree_required")
    if wtr is False:
        return True
    if str(wtr or "").strip().lower() in {"0", "false", "no", "off"}:
        return True
    if str(task.get("task_class") or "").lower() in {"operational", "verification", "read_only"}:
        if p.get("repo_optional") is not False and not str(task.get("repo") or "").strip():
            return True
    return title_is_lane_metadata(str(task.get("title") or ""))


def resolve_worktree_repo(task: dict[str, Any], *, inferred: str = "") -> str:
    """
    Repo para crear worktree en claim. Vacío = sin worktree.
    `inferred` suele venir de _infer_repo_from_task cuando no hay repo explícito.
    """
    explicit = str(task.get("repo") or "").strip()
    if worktree_explicitly_optional(task):
        if explicit and not is_false_repo_slug(explicit):
            return explicit
        return ""
    cand = explicit or (inferred or "").strip()
    if not cand or is_false_repo_slug(cand):
        return ""
    if title_is_lane_metadata(str(task.get("title") or "")) and not explicit:
        return ""
    return cand


def sanitize_repo_field(task: dict[str, Any]) -> str | None:
    """Limpia repo persistido en Mongo si es falso o incompatible con repo_optional."""
    r = str(task.get("repo") or "").strip() or None
    if not r:
        return None
    if is_false_repo_slug(r):
        return None
    p = _payload(task)
    if p.get("canonical_repo"):
        return r
    if p.get("repo_optional") is True or p.get("worktree_required") is False:
        return None
    if p.get("worktree_required") is True or str(task.get("task_class") or "").lower() == "coding":
        return r
    if worktree_explicitly_optional(task) or title_is_lane_metadata(str(task.get("title") or "")):
        return None
    return r