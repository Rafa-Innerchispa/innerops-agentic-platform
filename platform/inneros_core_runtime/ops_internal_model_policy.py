"""Economy defaults for internal OPS / canaries — cheapest tier per paid IDE provider."""
from __future__ import annotations

import os
from typing import Any

from inneros_core_runtime import interactive_ops_runner as ior

# Override via INNEROS_<PROV>_ECONOMY_MODEL or <PROV>_OPS_PINNED_MODEL at runtime.
ECONOMY_MODEL_DEFAULTS: dict[str, str] = {
    "codex": "gpt-4.1-mini",
    "antigravity": "gemini-2.5-flash-lite",
    "cursor": "composer-2.5-fast",
    "chatgpt": "gpt-4.1-mini",
    "gemini": "gemini-2.5-flash-lite",
}

RUNTIME_PIN_DEFAULTS: dict[str, str] = {
    "codex": "gpt-4.1-mini",
    "antigravity": "gemini-2.5-flash-lite",
    "cursor": "composer-2.5-fast",
}


def economy_model(provider: str) -> str:
    prov = ior.normalize_provider(provider)
    env_key = f"INNEROS_{prov.upper().replace('-', '_')}_ECONOMY_MODEL"
    return (
        os.getenv(env_key, "").strip()
        or os.getenv(f"{prov.upper()}_OPS_ECONOMY_MODEL", "").strip()
        or ECONOMY_MODEL_DEFAULTS.get(prov, "")
    )


def economy_report() -> dict[str, Any]:
    """Compare active pinned (env/default) vs recommended economy tier."""
    rows: list[dict[str, Any]] = []
    for prov in ("codex", "antigravity", "cursor"):
        active = ior.pinned_model(prov)
        econ = economy_model(prov)
        runtime_default = RUNTIME_PIN_DEFAULTS.get(prov, "")
        overpay = bool(econ and active and _tier_rank(active) > _tier_rank(econ))
        rows.append(
            {
                "provider": prov,
                "active_pinned": active,
                "economy_recommended": econ,
                "code_default_if_unset": runtime_default,
                "likely_overpay": overpay,
            }
        )
    return {"ok": True, "providers": rows, "hint": "Set CODEX_OPS_PINNED_MODEL / ANTIGRAVITY_OPS_PINNED_MODEL or task preferred_model"}


def _tier_rank(model: str) -> int:
    m = (model or "").lower()
    if "lite" in m or "mini" in m or "nano" in m:
        return 1
    if "flash" in m and "pro" not in m:
        return 2
    if "fast" in m:
        return 2
    if "terra" in m or "sol" in m or "medium" in m:
        return 4
    if "pro" in m or "opus" in m or "astra" in m:
        return 5
    return 3