"""Map OPS model_tier (economy|standard|frontier|local) to provider-specific model ids."""
from __future__ import annotations

import os
from typing import Any

from inneros_core_runtime import interactive_ops_runner as ior
from inneros_core_runtime.ops_internal_model_policy import economy_model

TIER_ALIASES = frozenset({"economy", "standard", "frontier", "local", "local_first"})

# Defaults when env override absent — align with inneros_core_runtime/openai_responses_provider tiers.
STANDARD_DEFAULTS: dict[str, str] = {
    "codex": "gpt-4.1",
    "antigravity": "gemini-3.8-flash-medium",
    "cursor": "composer-2.5",
    "gemini": "gemini-3.7-flash-medium",
    "chatgpt": "gpt-4.1",
}

FRONTIER_DEFAULTS: dict[str, str] = {
    "codex": "gpt-6.2-sol",
    "antigravity": "gemini-3.8-flash-medium",
    "cursor": "composer-2.5",
    "gemini": "gemini-3.7-flash-medium",
    "chatgpt": "gpt-6.2-sol",
}


def _env_tier_model(provider: str, tier: str) -> str:
    prov = ior.normalize_provider(provider)
    slug = prov.upper().replace("-", "_")
    tier_key = tier.upper().replace("-", "_")
    return os.getenv(f"INNEROS_{slug}_{tier_key}_MODEL", "").strip()


def normalize_model_tier(raw: str) -> str:
    t = (raw or "").strip().lower().replace("-", "_")
    if t in {"local", "local_first", "local_only"}:
        return "local"
    if t in {"eco", "cheap", "minimal"}:
        return "economy"
    if t in {"std", "normal", "default"}:
        return "standard"
    if t in {"hard", "p0", "frontier", "premium", "complex"}:
        return "frontier"
    return t if t in TIER_ALIASES else ""


def task_model_tier(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    raw = str(
        payload.get("model_tier")
        or task.get("model_tier")
        or payload.get("model_complexity_tier")
        or ""
    ).strip()
    if not raw:
        tc = str(task.get("task_class") or payload.get("task_class") or "").lower()
        if tc in {"architecture_complex", "critical_review", "complex_programming"}:
            return "frontier"
    return normalize_model_tier(raw)


def resolve_tier_model(provider: str, tier: str) -> str:
    """Return model id for tier, or empty if tier unknown."""
    prov = ior.normalize_provider(provider)
    tier_n = normalize_model_tier(tier)
    if not tier_n or tier_n == "local":
        return ""
    if tier_n == "economy":
        return economy_model(prov) or ior.pinned_model(prov)
    env_m = _env_tier_model(prov, tier_n)
    if env_m:
        return env_m
    if tier_n == "standard":
        return STANDARD_DEFAULTS.get(prov, "")
    if tier_n == "frontier":
        return FRONTIER_DEFAULTS.get(prov, "")
    return ""