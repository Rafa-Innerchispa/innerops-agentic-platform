#!/usr/bin/env python3
"""Print economy vs active OPS model pins (no Mongo writes)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from inneros_core_runtime.ops_internal_model_policy import economy_report  # noqa: E402


def main() -> int:
    print(json.dumps(economy_report(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())