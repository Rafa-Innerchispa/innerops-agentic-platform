#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
ROOT = PLATFORM.parent
sys.path.insert(0, str(PLATFORM))
from inneros_core_runtime.notion_bridge import notion_push_doc  # noqa: E402

CANDIDATES = [
    ROOT / "docs" / "LOCAL_DESIGN_STUDIO_V5_PACK.md",
    Path("/home/rlopez/inneros/inneros_core/docs/LOCAL_DESIGN_STUDIO_V5_PACK.md"),
]


def main() -> int:
    path = next((p for p in CANDIDATES if p.is_file()), None)
    if not path:
        print(json.dumps({"ok": False, "error": "missing_md"}))
        return 1
    out = notion_push_doc(
        "inneros_local_design_studio_v5_20261221",
        "Local Design Studio V5 — studio.design_pack.v1",
        path.read_text(encoding="utf-8"),
        str(path),
        status="Active",
        domain="Ops",
        audience="internal",
        dry_run=False,
    )
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())