#!/usr/bin/env python3
"""Smoke Local Design Studio via capability_gateway (Intel runtime)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
if str(PLATFORM) not in sys.path:
    sys.path.insert(0, str(PLATFORM))

from inneros_core_runtime.capability_gateway import capability_invoke  # noqa: E402


def main() -> int:
    brief = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    report: dict = {"checks": []}

    def _run(cap: str, params: dict, key: str) -> None:
        res = capability_invoke(cap, params, idempotency_key=f"studio-smoke-{key}")
        entry = {"capability": cap, "ok": bool(res.get("ok")), "error": res.get("error")}
        if res.get("ok"):
            result = res.get("result") or {}
            if cap == "studio.design_pack.v1":
                entry["pack_id"] = (result.get("pack") or {}).get("pack_id")
            elif cap == "studio.status.v1":
                entry["status"] = result
            elif cap == "studio.assets.v1" and isinstance(result, dict):
                entry["keys"] = sorted(result.keys())[:8]
            else:
                entry["result_keys"] = sorted(result.keys())[:8] if isinstance(result, dict) else None
        report["checks"].append(entry)

    _run("studio.status.v1", {}, "status")
    _run("studio.design_pack.v1", {"action": "get_pack"}, "v5-pack")
    _run("studio.assets.v1", {}, "assets")
    _run("studio.gpu_profile.v1", {"action": "state"}, "gpu")

    if brief:
        _run(
            "studio.design_pack.v1",
            {"action": "propose_storyboard", "title": "Smoke brief", "brief": brief[:4000]},
            "propose",
        )

    report["ok"] = all(c.get("ok") for c in report["checks"])
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())