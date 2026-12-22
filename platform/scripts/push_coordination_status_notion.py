#!/usr/bin/env python3
"""Push coordination status markdown to Notion (RalfIA docs DB)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
ROOT = PLATFORM.parent
for p in (ROOT, PLATFORM):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from inneros_core_runtime.notion_bridge import notion_push_doc  # noqa: E402

CANDIDATES = [
    Path("/home/rlopez/inneros/inneros_core/docs/INNEROS_COORDINATION_STATUS_NOTION_20261221.md"),
    ROOT / "docs" / "INNEROS_COORDINATION_STATUS_NOTION_20261221.md",
    PLATFORM.parent / "docs" / "INNEROS_COORDINATION_STATUS_NOTION_20261221.md",
]


def main() -> int:
    path = next((p for p in CANDIDATES if p.is_file()), None)
    if not path:
        print(json.dumps({"ok": False, "error": "status_md_missing", "tried": [str(p) for p in CANDIDATES]}))
        return 1
    body = path.read_text(encoding="utf-8")
    out = notion_push_doc(
        "inneros_coord_status_20261221",
        "InnerOS coordinación ac99/76f4/fe48 + Local Studio — auditoría 2026-12-21",
        body,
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