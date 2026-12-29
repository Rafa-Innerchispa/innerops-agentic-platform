#!/usr/bin/env python3
"""AG-62 OPS Independent Reviewer tick — run once (systemd timer)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import ops_independent_reviewer as oir  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="InnerOS OPS Independent Reviewer (AG-62)")
    ap.add_argument("--dry-run", action="store_true", help="assessment only; no verdict in Mongo")
    ap.add_argument("--apply", action="store_true", help="submit recommended verdicts")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--task-id", default="", help="single ops_… instead of queue scan")
    ap.add_argument("--no-evidence", action="store_true")
    args = ap.parse_args()

    auto_env = oir._bool_env("INNEROS_INDEPENDENT_REVIEWER_AUTO_APPLY", False)  # noqa: SLF001
    if args.apply:
        apply_verdict: bool | None = True
        dry = args.dry_run
    elif args.dry_run:
        apply_verdict = False
        dry = True
    else:
        apply_verdict = None
        dry = not auto_env
    if args.task_id.strip():
        report = oir.review_ops_task(
            args.task_id.strip(),
            dry_run=dry,
            apply_verdict=apply_verdict,
        )
    else:
        report = oir.review_ops_queue(limit=args.limit, dry_run=dry, apply_verdict=apply_verdict)
    if not args.no_evidence:
        report["evidence_path"] = oir.write_evidence(report)
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())