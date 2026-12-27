#!/usr/bin/env python3
"""Fast queue drainer — exits quickly when remediation_due_at queue is empty."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import ops_remediation_agent as ora  # noqa: E402
from inneros_core_runtime.ops_remediation_schedule import list_due_task_ids  # noqa: E402


def main() -> int:
    import os

    if os.getenv("INNEROS_VERIFICATION_FAST_LANE", "0").strip().lower() in {"1", "true", "yes"}:
        try:
            from inneros_core_runtime import ops_verification_fast_lane as ovfl

            fl = ovfl.run_fast_lane(limit=int(os.getenv("INNEROS_VERIFICATION_FAST_LANE_LIMIT", "8")), apply=True)
            print(json.dumps({"fast_lane": fl}, indent=2, ensure_ascii=False, default=str))
        except Exception as exc:
            print(json.dumps({"fast_lane": {"ok": False, "error": str(exc)[:300]}}))

    due = list_due_task_ids(limit=25)
    if not due:
        print(json.dumps({"ok": True, "due_count": 0, "skipped": "empty_queue"}))
        return 0
    report = ora.remediate_ops_tasks(limit=20, safety_net=False)
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())