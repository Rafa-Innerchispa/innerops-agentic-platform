"""AG-61 — Ops Remediation Agent entry for invoke_agent / pool."""

from __future__ import annotations

from typing import Any

from inneros_core_runtime import ops_remediation_agent as ora

AGENT_ID = "AG-61_OPS_REMEDIATION"


def run_ops_remediation(message: str = "", *, dry_run: bool = False, limit: int = 25) -> dict[str, Any]:
    del message  # tick is global; NL triggers manual run
    report = ora.remediate_ops_tasks(limit=limit, dry_run=dry_run)
    report["evidence_path"] = ora.write_evidence(report)
    return report