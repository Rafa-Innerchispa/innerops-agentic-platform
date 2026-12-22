#!/usr/bin/env python3
"""Push GitLab ContributorOps agent handbook to Notion docs DB."""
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

DOC = "gitlab_contributorops_agent_20261222"
CANDIDATES = [
    ROOT / "docs" / "GITLAB_CONTRIBUTOROPS_AGENT_NOTION_20261222.md",
    Path("/home/rlopez/inneros/inneros_core/docs/GITLAB_CONTRIBUTOROPS_AGENT_NOTION_20261222.md"),
]


def main() -> int:
    path = next((p for p in CANDIDATES if p.is_file()), None)
    if not path:
        print(json.dumps({"ok": False, "error": "md_missing"}))
        return 1
    body = path.read_text(encoding="utf-8")
    out = notion_push_doc(
        DOC,
        "Agente GitLab ContributorOps — fases 1-4 + estructura mínima (2026-12-22)",
        body,
        str(path),
        status="Active",
        domain="GitLab",
        audience="internal",
        dry_run=False,
    )
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())