#!/usr/bin/env python3
"""Run verification fast lane once (systemd / remediation hook)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import ops_verification_fast_lane as ovfl  # noqa: E402


def main() -> int:
    limit = int(__import__("os").getenv("INNEROS_VERIFICATION_FAST_LANE_LIMIT", "8"))
    out = ovfl.run_fast_lane(limit=limit, apply=True)
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())