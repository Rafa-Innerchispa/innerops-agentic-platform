"""AG-62 — OPS Independent Reviewer entry for invoke_agent / A2A / MCP."""

from __future__ import annotations

from typing import Any

from inneros_core_runtime import ops_independent_reviewer as oir

AGENT_ID = "AG-62_OPS_INDEPENDENT_REVIEWER"


def run_ops_independent_reviewer(
    message: str = "",
    *,
    dry_run: bool = True,
    limit: int = 10,
    apply_verdict: bool | None = None,
) -> dict[str, Any]:
    task_id, scan_all = oir.parse_message(message)
    if task_id and not scan_all:
        report = oir.review_ops_task(
            task_id,
            dry_run=dry_run,
            apply_verdict=apply_verdict,
        )
    else:
        report = oir.review_ops_queue(limit=limit, dry_run=dry_run, apply_verdict=apply_verdict)
    if not dry_run:
        report["evidence_path"] = oir.write_evidence(report)
    elif isinstance(report.get("results"), list) and report.get("scanned", 0) > 0:
        report["evidence_path"] = oir.write_evidence(report)
    return report