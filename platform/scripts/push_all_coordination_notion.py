#!/usr/bin/env python3
"""Push audit docs + fila informativa en RalfIA Coordination (status=Completed)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

PLATFORM = Path(__file__).resolve().parents[1]
ROOT = PLATFORM.parent
for p in (ROOT, PLATFORM):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from inneros_core_runtime.notion_bridge import notion_push_doc  # noqa: E402
from inneros_core_runtime.notion_coordination import (  # noqa: E402
    _prop_rt,
    _prop_select,
    _prop_date,
)
from inneros_core_runtime.settings import NOTION_API_TOKEN, NOTION_COORDINATION_DATABASE_ID
from raphiia_openai.notion_bridge import NOTION_API_BASE, _headers, _ok_or_error

AUDIT_CORRELATION = "INNEROS-CURSOR-AUDIT-20261221"
DOC_PUSHES = [
    (
        "inneros_coord_status_20261221",
        "InnerOS coordinación ac99/76f4/fe48 + Local Studio — auditoría 2026-12-21",
        [
            ROOT / "docs" / "INNEROS_COORDINATION_STATUS_NOTION_20261221.md",
            Path("/home/rlopez/inneros/inneros_core/docs/INNEROS_COORDINATION_STATUS_NOTION_20261221.md"),
        ],
    ),
    (
        "inneros_coord_automation_20261221",
        "InnerOS coordinación + OPS automation (2026-12-21)",
        [
            ROOT / "docs" / "INNEROS_COORDINATION_AUTOMATION_HANDOFF_20261221.md",
            Path("/home/rlopez/inneros/inneros_core/docs/INNEROS_COORDINATION_AUTOMATION_HANDOFF_20261221.md"),
        ],
    ),
    (
        "inneros_local_design_studio_v5_20261221",
        "Local Design Studio V5 — studio.design_pack.v1",
        [
            ROOT / "docs" / "LOCAL_DESIGN_STUDIO_V5_PACK.md",
            Path("/home/rlopez/inneros/inneros_core/docs/LOCAL_DESIGN_STUDIO_V5_PACK.md"),
        ],
    ),
]


def _resolve_md(candidates: list[Path]) -> Path | None:
    return next((p for p in candidates if p.is_file()), None)


def push_docs() -> list[dict]:
    results: list[dict] = []
    for doc_id, title, candidates in DOC_PUSHES:
        path = _resolve_md(candidates)
        if not path:
            results.append({"ok": False, "doc_id": doc_id, "error": "missing_md"})
            continue
        body = path.read_text(encoding="utf-8")
        out = notion_push_doc(
            doc_id,
            title,
            body,
            str(path),
            status="Active",
            domain="Ops",
            audience="internal",
            dry_run=False,
        )
        results.append({"doc_id": doc_id, **out})
    return results


def push_coordination_row(*, doc_urls: list[str]) -> dict:
    db = (NOTION_COORDINATION_DATABASE_ID or "").strip()
    if not NOTION_API_TOKEN:
        return {"ok": False, "error": "NOTION_API_TOKEN missing"}
    if not db:
        return {"ok": False, "error": "NOTION_COORDINATION_DATABASE_ID missing"}

    summary_lines = [
        "Cursor cerró auditoría coordinación + Local Design Studio (2026-12-21).",
        "OPS: ops_401ee72cac99 (ac99), ops_bdac6c9876f4 (76f4), ops_3d72a497fe48 (fe48) = COMPLETED_VERIFIED.",
        "Docs Notion (doc_id): inneros_coord_status_20261221, inneros_coord_automation_20261221.",
    ]
    if doc_urls:
        summary_lines.append("URLs docs: " + " | ".join(doc_urls[:4]))

    properties = {
        "Asunto": {"title": [{"type": "text", "text": {"content": "Auditoría Cursor — AC99/76F4/FE48 + Local Studio"}}]},
        "agent_dest": _prop_select("chatgpt"),
        "priority": _prop_select("high"),
        "status": _prop_select("Completed"),
        "from_agent": _prop_rt("cursor"),
        "correlation_id": _prop_rt(AUDIT_CORRELATION),
        "source": _prop_select("mcp"),
        "body": _prop_rt(
            "Revisar docs sincronizados. Continuar diseño Local Design Studio (FE48 studio.* :8767). "
            "Acotaciones AC99 documentadas en inneros_coord_status_20261221."
        ),
        "last_response": _prop_rt("\n".join(summary_lines)),
        "last_response_at": _prop_date(__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()),
    }
    payload = {"parent": {"database_id": db}, "properties": properties}
    with httpx.Client(timeout=45) as client:
        resp = client.post(f"{NOTION_API_BASE}/pages", headers=_headers(), json=payload)
    return _ok_or_error(resp)


def main() -> int:
    docs = push_docs()
    urls = [d.get("url") for d in docs if d.get("ok") and d.get("url")]
    row = push_coordination_row(doc_urls=[u for u in urls if u])
    out = {"ok": all(d.get("ok") for d in docs) and row.get("ok"), "docs": docs, "coordination_row": row}
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())