#!/usr/bin/env python3
"""AG-61 Ops Remediation tick — run once (systemd timer)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inneros_core_runtime import ops_remediation_agent as ora  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="InnerOS Ops Remediation Agent (AG-61)")
    ap.add_argument("--dry-run", action="store_true", help="classify only; no Mongo/Temporal mutations")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--no-evidence", action="store_true")
    args = ap.parse_args()

    report = ora.remediate_ops_tasks(limit=args.limit, dry_run=args.dry_run)
    if not args.no_evidence:
        report["evidence_path"] = ora.write_evidence(report)
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())