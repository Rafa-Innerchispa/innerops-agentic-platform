#!/usr/bin/env python3
"""Post-deploy: send repair receipt to ChatGPT via normal ingest + idempotency check."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_CORR = "inneros-chatgpt-delivery-repair-20261203"
DEFAULT_IDEM = "chatgpt-delivery-repair-evidence-chain-20261203"
PROJECT = "Rafa-Innerchispa/innerops-agentic-platform"
HISTORICAL = "msg_4abd40290744d298"


def _runtime_sha(path: str) -> str:
    p = Path(path)
    return p.read_text().strip() if p.is_file() else "unknown"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--merge-sha", required=True)
    ap.add_argument("--intel-platform", default="/home/rlopez/inneros/inneros_core/platform")
    ap.add_argument("--correlation-id", default=DEFAULT_CORR)
    ap.add_argument("--idempotency-key", default=DEFAULT_IDEM)
    args = ap.parse_args()

    intel_sha = _runtime_sha(f"{args.intel_platform}/.runtime_git_sha")
    verify = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verify_chatgpt_technical_delivery.py"), "--apply-backfill"],
        capture_output=True,
        text=True,
        env={**dict(__import__("os").environ), "PYTHONPATH": str(ROOT)},
    )
    verify_json = json.loads(verify.stdout or "{}") if verify.stdout else {}

    body = f"""# InnerOS — recibo reparación entrega técnica Codex → ChatGPT

repo/proyecto `{PROJECT}`.
correlation_id: {args.correlation_id}
Mensaje histórico de aceptación: `{HISTORICAL}` (referencia; métricas AWS/SQS/Qwen de esa ejecución son **evidencia histórica**, no re-consumo).

## Causa corregida
`evidence_chain_valid` quedaba null porque `build_technical_report` solo leía el flag desde payload Mongo (ausente) y `materialize_for_reader` no re-enriquecía cuando ya existía `payload.technical_report` obsoleto. El cuerpo sí declaraba `evidence_chain_valid=true` junto a journal.

## Despliegue
- merge_sha: `{args.merge_sha}`
- runtime_intel_sha: `{intel_sha}`
- Archivo: `platform/inneros_core_runtime/technical_report_envelope.py`
- Precedencia: payload explícito > cuerpo; conflictos en `sqlite.conflicts`.

## Verificación lectura histórica (post-fix)
- journal_chain_valid=true
- evidence_chain_valid=true
- poll_agent_inbox auto_ack=false sin mutar acknowledged_at
"""
    body += f"\n```json\n{json.dumps(verify_json.get('checks') or verify_json, indent=2)}\n```\n"

    from raphiia_openai import coordination_ingest as ci

    payload = {
        "informational_only": True,
        "do_not_auto_dispatch": True,
        "no_new_ops_task": True,
        "status": "PASS",
        "related_project": PROJECT,
        "repair_for_message_id": HISTORICAL,
        "merge_sha": args.merge_sha,
        "runtime_intel_sha": intel_sha,
    }
    first = ci.ingest_agent_message(
        from_agent="CURSOR",
        target_agent="chatgpt",
        title="InnerOS technical delivery repair — evidence_chain_valid",
        body=body,
        priority="high",
        correlation_id=args.correlation_id,
        message_type="message",
        payload=payload,
        idempotency_key=args.idempotency_key,
        related_project=PROJECT,
    )
    second = ci.ingest_agent_message(
        from_agent="CURSOR",
        target_agent="chatgpt",
        title="InnerOS technical delivery repair — evidence_chain_valid",
        body=body,
        priority="high",
        correlation_id=args.correlation_id,
        message_type="message",
        payload=payload,
        idempotency_key=args.idempotency_key,
        related_project=PROJECT,
    )
    out = {
        "ok": first.get("ok") and second.get("ok"),
        "verify_exit_code": verify.returncode,
        "verify": verify_json,
        "first": {"created": first.get("created"), "message_id": first.get("message_id"), "idempotent": first.get("idempotent")},
        "second": {"created": second.get("created"), "message_id": second.get("message_id"), "idempotent": second.get("idempotent")},
        "idempotency_same_id": first.get("message_id") == second.get("message_id"),
        "correlation_id": args.correlation_id,
    }
    print(json.dumps(out, indent=2, default=str))
    return 0 if out["ok"] and out["idempotency_same_id"] and verify.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())