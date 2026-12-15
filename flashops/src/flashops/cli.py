from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from flashops.correlate import correlate_local
from flashops.synthetic import burst_scenario


def main() -> None:
    parser = argparse.ArgumentParser(description="InnerOS FlashOps demo CLI")
    parser.add_argument(
        "--receipt",
        type=Path,
        default=Path("flashops/receipts/latest.json"),
        help="Where to write evidence receipt JSON",
    )
    parser.add_argument(
        "--approve",
        action="store_true",
        help="Simulate human approval gate (stdout only)",
    )
    args = parser.parse_args()

    events = burst_scenario()
    incident = correlate_local(events)
    receipt = incident.to_receipt()
    receipt["human_approved"] = bool(args.approve)
    receipt["inference_lane"] = "local_rule_correlator"

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2), encoding="utf-8")

    print(json.dumps(receipt, indent=2))
    if not args.approve:
        print(
            "\n[gate] Human approval pending — re-run with --approve to close incident.",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()