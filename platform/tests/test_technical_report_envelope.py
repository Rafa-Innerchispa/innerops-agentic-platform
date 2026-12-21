"""Regression: Codex technical status → ChatGPT readable structured payload."""
from __future__ import annotations

import unittest

from inneros_core_runtime import technical_report_envelope as tre
from inneros_core_runtime.memory import agent_messages as am


ACCEPTANCE_BODY = """# AWS MSP — prueba única SQS → Qwen → SQLite → ACK: PASS

Aprobación auténtica, limitada a `aws_msp.lab_consume_once`, repo/proyecto `Rafa-Innerchispa/inneros-autonomous-msp`, nodo `amd`, TTL 10 minutos.

Cola: `inneros-msp-lab2026-alarm-events`.
- Ejecución: **received=1, ingested=1, deleted=1, duplicates=0, ignored=0, retry_pending=0**.
Se utilizó el mensaje ya existente de la alarma sintética del laboratorio.

## Inferencia Qwen real y local
- Modelo: `QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ`.
- Request ID: `chatcmpl-98869eccedaf652d`.
- Latencia: **4.313,9 ms**.
- Tokens: **106 entrada + 284 salida = 390**.
- `persisted_in_sqlite=true`, `journal_chain_valid=true`, `evidence_chain_valid=true`, `qwen_inference_evidenced=true`.
- `ack_recorded=true`.

SQLite: **1 incidente, 4 revisiones/filas**.
"""

ACCEPTANCE_PAYLOAD = {
    "informational_only": True,
    "do_not_auto_dispatch": True,
    "no_new_ops_task": True,
    "status": "PASS",
    "consume_execution_id": "exec_9af33cb6a05c",
    "evidence_execution_id": "exec_f984da468cbe",
    "received": 1,
    "ingested": 1,
    "deleted": 1,
    "retry_pending": 0,
    "journal_chain_valid": True,
    "ack_recorded": True,
}


class TechnicalReportEnvelopeTests(unittest.TestCase):
    def test_msg_4abd40290744d298_related_project_from_body(self) -> None:
        project = tre.extract_related_project(
            body=ACCEPTANCE_BODY,
            title="AWS MSP E2E PASS",
            payload=ACCEPTANCE_PAYLOAD,
            correlation_id="aws-iam-202111353246-20261201",
        )
        self.assertEqual(project, "Rafa-Innerchispa/inneros-autonomous-msp")

    def test_acceptance_controls_in_technical_report(self) -> None:
        report = tre.build_technical_report(
            body=ACCEPTANCE_BODY,
            title="AWS MSP E2E PASS",
            payload=ACCEPTANCE_PAYLOAD,
            correlation_id="aws-iam-202111353246-20261201",
            from_agent="codex",
        )
        self.assertEqual(report["sqs"]["received"], 1)
        self.assertEqual(report["sqs"]["processed"], 1)
        self.assertEqual(report["sqs"]["deleted"], 1)
        self.assertAlmostEqual(report["inference"]["latency_ms"], 4313.9, places=1)
        self.assertEqual(report["inference"]["tokens_total"], 390)
        self.assertEqual(report["sqlite"]["incidents"], 1)
        self.assertEqual(report["sqlite"]["revisions"], 4)
        self.assertTrue(report["sqlite"]["journal_chain_valid"])
        self.assertTrue(report["sqlite"]["evidence_chain_valid"])
        self.assertEqual(report["sqlite"]["field_provenance"]["journal_chain_valid"], "payload")
        self.assertEqual(report["sqlite"]["field_provenance"]["evidence_chain_valid"], "body")
        self.assertTrue(report["ack"]["recorded"])
        self.assertEqual(report["event_origin"], "aws_msp_lab_synthetic_alarm")
        self.assertTrue(report["provenance"]["do_not_link_cloudtrail_ops"])

    def test_poll_auto_ack_false_does_not_mutate(self) -> None:
        status_before = "open"
        fake = {
            "message_id": "msg_test_readonly",
            "target_agent": "chatgpt",
            "status": status_before,
            "body": ACCEPTANCE_BODY,
            "title": "t",
            "payload": ACCEPTANCE_PAYLOAD,
        }

        class _FakeCursor:
            def sort(self, *a, **kw):
                return self

            def limit(self, n):
                return self

            def __iter__(self):
                return iter([fake])

        class _FakeCol:
            def find(self, filt, *a, **kw):
                return _FakeCursor()

        class _FakeDb:
            def __getitem__(self, name):
                return _FakeCol()

        import inneros_core_runtime.memory.agent_messages as mod
        from unittest.mock import patch

        with patch.object(mod.mongo_store, "get_db", return_value=_FakeDb()):
            out = mod.poll_agent_inbox(agent="chatgpt", limit=5, auto_ack=False)
        self.assertFalse(out.get("auto_ack"))
        self.assertEqual(out.get("acknowledged"), [])
        self.assertEqual(fake["status"], status_before)

    def test_chain_fields_independent_no_cross_copy(self) -> None:
        body = "journal_chain_valid=true evidence_chain_valid=false"
        report = tre.build_technical_report(
            body=body,
            title="t",
            payload={"journal_chain_valid": True},
            correlation_id=None,
        )
        self.assertTrue(report["sqlite"]["journal_chain_valid"])
        self.assertFalse(report["sqlite"]["evidence_chain_valid"])
        self.assertEqual(report["sqlite"]["field_provenance"]["evidence_chain_valid"], "body")

    def test_chain_unknown_when_no_evidence(self) -> None:
        report = tre.build_technical_report(body="no flags", title="t", payload={}, correlation_id=None)
        self.assertIsNone(report["sqlite"]["journal_chain_valid"])
        self.assertIsNone(report["sqlite"]["evidence_chain_valid"])

    def test_chain_payload_body_conflict_visible(self) -> None:
        body = "evidence_chain_valid=true"
        report = tre.build_technical_report(
            body=body,
            title="t",
            payload={"evidence_chain_valid": False},
            correlation_id=None,
        )
        self.assertFalse(report["sqlite"]["evidence_chain_valid"])
        self.assertIn("evidence_chain_valid", report["sqlite"]["conflicts"])

    def test_materialize_refreshes_stale_technical_report_sqlite(self) -> None:
        doc = {
            "body": ACCEPTANCE_BODY,
            "title": "AWS MSP E2E PASS",
            "payload": {
                **ACCEPTANCE_PAYLOAD,
                "technical_report": {
                    "sqlite": {"journal_chain_valid": True, "evidence_chain_valid": None},
                },
            },
        }
        out = tre.materialize_for_reader(doc)
        self.assertTrue(out["technical_report"]["sqlite"]["evidence_chain_valid"])

    def test_allowlist_normalizes_venv_python(self) -> None:
        from inneros_core_runtime import local_execution_plane as lep

        cmd = ["/home/rlopez/inneros/inneros_core/platform/venv/bin/python3", "-c", "import sys; sys.exit(0)"]
        self.assertTrue(lep._command_allowed(cmd, "python-tests"))


if __name__ == "__main__":
    unittest.main()