#!/usr/bin/env python3
"""Governed re-submit of cursor_execution_complete when headless evidence exists but gate failed."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import ops_governed_headless_completion as oghc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--apply", action="store_true", help="Submit Temporal signal (default dry-run)")
    ap.add_argument("--actor", default="ops_resubmit_headless_temporal_signal")
    args = ap.parse_args()
    out = oghc.resubmit_verification_headless_completion(
        args.task_id,
        dry_run=not args.apply,
        actor=args.actor,
    )
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())