#!/usr/bin/env python3
"""Reconcile 76F4/FE48 review contradictions (dry-run default)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import ops_durable_review_loop as odrl  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true", help="Set dry_run=false (requires live Mongo)")
    args = parser.parse_args()
    dry = not args.apply

    out76 = odrl.reconcile_completed_vs_review_required(
        "ops_bdac6c9876f4",
        preserve_commit_sha="d9f47fd1728331d62cbe10775265d64df709d23f",
        dry_run=dry,
    )
    out48 = odrl.reconcile_false_pass_reopen(
        "ops_3d72a497fe48",
        preserve_commit_sha="d256c5a62522392c96e868327f10e6e93b8e83d0",
        dry_run=dry,
    )
    print(json.dumps({"ops_bdac6c9876f4": out76, "fe48_reopen": out48}, indent=2, default=str))
    return 0 if out76.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())