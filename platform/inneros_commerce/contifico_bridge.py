"""Read-only Contífico bridge — never invent inventory or cost rows."""

from __future__ import annotations

import os
from typing import Any


def contifico_enabled() -> bool:
    return os.environ.get("INNEROS_CONTIFICO_BRIDGE", "").lower() in ("1", "true", "yes")


def inventory_hint_for_sku(sku: str) -> dict[str, Any]:
    """Optional cost/availability hint for operator pricing (not buyer-facing)."""
    if not contifico_enabled():
        return {"ok": False, "error": "contifico_bridge_disabled", "sku": sku}
    return {
        "ok": False,
        "error": "contifico_snapshot_required",
        "sku": sku,
        "note": "Use inneros_core_runtime Contífico MCP tools on AMD; commerce does not fabricate rows.",
    }