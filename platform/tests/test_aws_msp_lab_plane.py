from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import aws_msp_lab_plane as lab


class AwsMspLabPlaneTests(unittest.TestCase):
    def test_action_rejects_unknown(self) -> None:
        with self.assertRaises(ValueError):
            lab._require_action("run_shell")

    def test_template_rejects_unknown_resources(self) -> None:
        bad = {"Resources": {"EvilResource": {"Type": "AWS::S3::Bucket"}}}
        out = lab._validate_template_resources(bad)
        self.assertFalse(out.get("ok"))
        self.assertIn("unexpected", out)

    def test_sts_rejects_wrong_account(self) -> None:
        session = MagicMock()
        session.client.return_value.get_caller_identity.return_value = {
            "Account": "111111111111",
            "Arn": "arn:aws:iam::111111111111:user/x",
        }
        out = lab._sts_identity(session)
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "account_mismatch")

    def test_sts_rejects_root(self) -> None:
        session = MagicMock()
        session.client.return_value.get_caller_identity.return_value = {
            "Account": lab.EXPECTED_ACCOUNT,
            "Arn": f"arn:aws:iam::{lab.EXPECTED_ACCOUNT}:root",
        }
        out = lab._sts_identity(session)
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "root_principal_denied")

    class _FakeClientError(Exception):
        def __init__(self, response: dict) -> None:
            self.response = response

    @patch.object(lab, "_on_amd_host", return_value=True)
    @patch.object(lab, "_sts_identity", return_value={"ok": True, "account": lab.EXPECTED_ACCOUNT})
    @patch.object(lab, "_boto_session")
    def test_lab_status_not_found(self, _boto, _sts, _host) -> None:
        session = MagicMock()
        _boto.return_value = (session, MagicMock())
        cfn = MagicMock()
        cfn.describe_stacks.side_effect = self._FakeClientError(
            {"Error": {"Code": "ValidationError", "Message": "Stack does not exist"}}
        )
        session.client.return_value = cfn
        out = lab.lab_status()
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("stack_status"), "NOT_FOUND")
        cfn.describe_stacks.assert_called_once_with(StackName=lab.ALLOWED_STACK)
        cfn.create_stack.assert_not_called()

    @patch.object(lab, "_on_amd_host", return_value=True)
    @patch.object(lab, "_load_template_body", return_value='{"Resources":{"AlarmEventsQueue":{"Type":"AWS::SQS::Queue"}}}')
    @patch.object(lab, "_sts_identity", return_value={"ok": True, "account": lab.EXPECTED_ACCOUNT})
    def test_deploy_requires_approval(self, _sts, _tmpl, _amd) -> None:
        out = lab.lab_deploy(approval_id="")
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "owner_approval_required")

    def test_response_redacts_credential_fields(self) -> None:
        raw = {"accesskey": "AKIAIOSFODNN7EXAMPLE", "nested": {"sessiontoken": "tok"}}
        out = lab._redact(raw)
        self.assertEqual(out["accesskey"], "[REDACTED]")
        self.assertEqual(out["nested"]["sessiontoken"], "[REDACTED]")

    def test_governance_constants(self) -> None:
        self.assertEqual(lab.ALLOWED_STACK, "inneros-msp-lab-20261129")
        self.assertEqual(lab.EXPECTED_ACCOUNT, "202111353246")
        self.assertIn("deploy", lab.ALLOWED_ACTIONS)

    def test_capability_search_includes_aws_msp(self) -> None:
        from inneros_core_runtime.capability_gateway import capability_search

        hits = capability_search("aws msp lab", max_results=30)
        results = hits if isinstance(hits, list) else hits.get("capabilities", [])
        ids = {h.get("capability_id") for h in results}
        self.assertIn("aws_msp.lab_status.v1", ids)
        self.assertIn("aws_msp.lab_transport_status.v1", ids)
        self.assertIn("aws_msp.lab_consume_once.v1", ids)
        self.assertIn("aws_msp.lab_incident_evidence.v1", ids)

    @patch.object(lab, "_on_amd_host", return_value=True)
    @patch.object(lab, "_consumer_profile_configured", return_value=False)
    @patch.object(lab, "_sts_identity", return_value={"ok": True, "account": lab.EXPECTED_ACCOUNT, "region": lab.EXPECTED_REGION})
    @patch.object(lab, "_boto_session")
    def test_transport_status_read_only_all_three_services(self, _boto, _sts, _cfg, _host) -> None:
        session = MagicMock()
        _boto.return_value = (session, MagicMock())
        cw = MagicMock()
        cw.describe_alarms.return_value = {
            "MetricAlarms": [
                {
                    "AlarmName": lab.ALARM_NAME,
                    "StateValue": "ALARM",
                    "StateUpdatedTimestamp": "2026-12-02T04:55:00+00:00",
                    "StateReason": "Threshold Crossed for 10.0.0.1 arn:aws:iam::202111353246:role/test",
                    "ActionsEnabled": False,
                }
            ]
        }
        eb = MagicMock()
        eb.describe_rule.return_value = {
            "Name": lab.RULE_NAME,
            "State": "ENABLED",
            "Arn": f"arn:aws:events:{lab.EXPECTED_REGION}:{lab.EXPECTED_ACCOUNT}:rule/{lab.RULE_NAME}",
        }
        eb.list_targets_by_rule.return_value = {
            "Targets": [{"Id": "AlarmEventsQueueTarget", "Arn": lab.EXPECTED_QUEUE_ARN}]
        }
        sqs = MagicMock()
        sqs.get_queue_attributes.return_value = {
            "Attributes": {
                "QueueArn": lab.EXPECTED_QUEUE_ARN,
                "SqsManagedSseEnabled": "true",
                "RedrivePolicy": json.dumps(
                    {
                        "deadLetterTargetArn": f"arn:aws:sqs:{lab.EXPECTED_REGION}:{lab.EXPECTED_ACCOUNT}:inneros-msp-lab2026-alarm-dlq",
                        "maxReceiveCount": 5,
                    }
                ),
                "ApproximateNumberOfMessages": "1",
                "ApproximateNumberOfMessagesNotVisible": "0",
                "ApproximateNumberOfMessagesDelayed": "0",
                "LastModifiedTimestamp": "1796187200",
            }
        }
        clients = {"cloudwatch": cw, "events": eb, "sqs": sqs, "cloudformation": MagicMock()}
        session.client.side_effect = lambda name, **_kw: clients[name]

        out = lab.lab_transport_status()
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("read_only"))
        self.assertEqual(out["alarm"]["state_value"], "ALARM")
        self.assertNotIn("10.0.0.1", out["alarm"]["state_reason_summary"])
        self.assertNotIn("arn:aws:iam", out["alarm"]["state_reason_summary"])
        self.assertTrue(out["eventbridge"]["queue_target_matched"])
        self.assertEqual(out["sqs"]["approximate_number_of_messages"], 1)
        self.assertTrue(out["sqs"]["dlq_configured"])
        self.assertEqual(out["consumer_iam_readiness"]["status"], "BLOCKED_IAM")
        cw.put_metric_data.assert_not_called()
        sqs.receive_message.assert_not_called()
        sqs.delete_message.assert_not_called()

    @patch.object(lab, "_on_amd_host", return_value=True)
    def test_transport_status_rejects_unexpected_params(self, _host) -> None:
        out = lab.lab_transport_status(queue_url="https://evil.example.com/q")
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "unexpected_parameters_denied")

    @patch.object(lab, "_on_amd_host", return_value=True)
    def test_consume_once_rejects_missing_approval_before_aws(self, _host) -> None:
        with patch.object(lab, "_consumer_boto_session") as c_sess:
            out = lab.lab_consume_once(approval_id="")
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("error"), "owner_approval_required")
            c_sess.assert_not_called()

    @patch.object(lab, "_on_amd_host", return_value=True)
    def test_consume_once_rejects_arbitrary_parameters(self, _host) -> None:
        out = lab.lab_consume_once(approval_id="appr_123", model="gpt-4", command="ls")
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "unexpected_parameters_denied")

    @patch.object(lab, "_on_amd_host", return_value=True)
    @patch.object(lab, "_validate_owner_approval", return_value={"ok": True, "full_action": "aws_msp.lab_consume_once"})
    @patch.object(lab, "_consumer_profile_configured", return_value=False)
    def test_consume_once_blocks_iam_without_consuming_approval(self, _cfg, _val, _host) -> None:
        with patch.object(lab, "_consume_owner_approval") as consume_mock:
            out = lab.lab_consume_once(approval_id="appr_valid_1")
            self.assertFalse(out.get("ok"))
            self.assertEqual(out.get("status"), "BLOCKED_IAM")
            self.assertEqual(out.get("error"), "consumer_iam_required")
            self.assertEqual(out.get("required_aws_profile"), lab.CONSUMER_AWS_PROFILE)
            self.assertEqual(out.get("expected_role_arn"), lab.EXPECTED_CONSUMER_ROLE_ARN)
            self.assertFalse(out.get("owner_approval_consumed"))
            consume_mock.assert_not_called()

    def test_consumer_sts_refuses_deployer_role_fallback(self) -> None:
        session = MagicMock()
        session.client.return_value.get_caller_identity.return_value = {
            "Account": lab.EXPECTED_ACCOUNT,
            "Arn": f"arn:aws:sts::{lab.EXPECTED_ACCOUNT}:assumed-role/InnerOSMSPLabDeployerRole/test",
        }
        session.get_credentials.return_value.method = "custom-process"
        session.get_credentials.return_value.get_frozen_credentials.return_value.token = "tok"
        out = lab._consumer_sts_identity(session)
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("status"), "BLOCKED_IAM")
        self.assertEqual(out.get("reason"), "dedicated_consumer_role_required")

    @patch.object(lab, "_on_amd_host", return_value=True)
    @patch.object(lab, "_validate_owner_approval", return_value={"ok": True, "full_action": "aws_msp.lab_consume_once"})
    @patch.object(lab, "_consume_owner_approval", return_value={"ok": True, "owner_approval_consumed": True})
    @patch.object(lab, "_consumer_profile_configured", return_value=True)
    @patch.object(lab, "_consumer_boto_session")
    @patch.object(lab, "_consumer_sts_identity", return_value={"ok": True, "principal_type": "assumed_role", "account": lab.EXPECTED_ACCOUNT})
    @patch("subprocess.run")
    def test_consume_once_executes_bounded_qwen_only_when_approved_and_iam_ready(
        self, mock_run, _cid, _cboto, _cfg, mock_consume, _val, _host
    ) -> None:
        import tempfile
        from pathlib import Path

        _cboto.return_value = (MagicMock(), MagicMock())
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"status": "PASS", "received": 1, "processed": 1, "acknowledged": 1, "retry_pending": 0, "bedrock_enabled": False}),
        )
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "repo"
            (fake_repo / "scripts").mkdir(parents=True)
            fake_script = fake_repo / "scripts" / "sqs_pull_once.py"
            fake_script.write_text("# stub", encoding="utf-8")
            fake_db = Path(tmp) / "state" / "journal.sqlite3"
            with patch.object(lab, "DEFAULT_REPO_ROOT", fake_repo), patch.object(lab, "DEFAULT_INCIDENT_DB", fake_db):
                out = lab.lab_consume_once(approval_id="appr_valid_2")
            self.assertTrue(out.get("ok"))
            self.assertTrue(out.get("owner_approval_consumed"))
            self.assertFalse(out.get("bedrock_enabled"))
            mock_consume.assert_called_once_with("appr_valid_2", "aws_msp.lab_consume_once")
            cmd, kwargs = mock_run.call_args.args[0], mock_run.call_args.kwargs
            self.assertIn("--poll-once", cmd)
            env = kwargs["env"]
            self.assertEqual(env["INNEROS_MSP_ENABLE_SQS_POLL"], "YES")
            self.assertEqual(env["INNEROS_MSP_AWS_MODE"], "disabled")
            self.assertEqual(env["AWS_PROFILE"], lab.CONSUMER_AWS_PROFILE)
            self.assertEqual(env["QWEN_MODEL"], lab.LOCAL_QWEN_MODEL)
            self.assertEqual(env["QWEN_BASE_URL"], lab.LOCAL_QWEN_ENDPOINT)
            self.assertNotIn("AWS_ACCESS_KEY_ID", env)

    @patch.object(lab, "_on_amd_host", return_value=True)
    def test_incident_evidence_returns_empty_and_never_creates_db(self, _host) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            missing_db = Path(tmp) / "does_not_exist.sqlite3"
            with patch.object(lab, "DEFAULT_INCIDENT_DB", missing_db):
                out = lab.lab_incident_evidence()
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), "EMPTY")
            self.assertFalse(out.get("journal_exists"))
            self.assertFalse(out.get("qwen_inference_evidenced"))
            self.assertFalse(missing_db.exists())

    @patch.object(lab, "_on_amd_host", return_value=True)
    def test_incident_evidence_reads_valid_sqlite_chain_sanitized(self, _host) -> None:
        import hashlib
        import sqlite3
        import tempfile
        from pathlib import Path

        def _make_receipt(inc_id, tenant, ev_name, details, prev):
            rec = {"at": "2026-12-02T05:00:00+00:00", "incident_id": inc_id, "tenant": tenant, "event": ev_name, "details": details, "prev_sha256": prev}
            rec["sha256"] = hashlib.sha256(lab._encode_canonical(rec).encode()).hexdigest()
            return rec

        r1 = _make_receipt("inc-synth-01", "synthetic-tenant", "received", {"raw_secret_prompt": "DO_NOT_LEAK"}, None)
        r2 = _make_receipt(
            "inc-synth-01",
            "synthetic-tenant",
            "local_diagnosis",
            {
                "available": True,
                "model_id": lab.LOCAL_QWEN_MODEL,
                "request_id": "chatcmpl-test-123",
                "summary_sha256": "a" * 64,
                "latency_ms": 420.5,
                "provider_verified": "local_http_200",
                "input_mode": "private_local_http",
                "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80},
                "raw_answer": "SENSITIVE_TEXT_MUST_NOT_APPEAR",
            },
            r1["sha256"],
        )
        r3 = _make_receipt("inc-synth-01", "synthetic-tenant", "awaiting_approval", {}, r2["sha256"])
        doc = {
            "tenant": "synthetic-tenant",
            "incident_id": "inc-synth-01",
            "category": "cloudwatch_alarm",
            "status": "awaiting_approval",
            "approval": "pending",
            "evidence": [r1, r2, r3],
        }
        raw_doc = lab._encode_canonical(doc)
        j_sha = hashlib.sha256(
            lab._encode_canonical(
                {"tenant": "synthetic-tenant", "incident_id": "inc-synth-01", "revision": 1, "document": doc, "previous_sha256": None}
            ).encode()
        ).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "lab_incident_journal.sqlite3"
            conn = sqlite3.connect(str(db_file))
            conn.execute(
                "CREATE TABLE incident_journal (sequence INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT, incident_id TEXT, revision INTEGER, document TEXT, previous_sha256 TEXT, sha256 TEXT)"
            )
            conn.execute(
                "INSERT INTO incident_journal (tenant, incident_id, revision, document, previous_sha256, sha256) VALUES (?, ?, ?, ?, ?, ?)",
                ("synthetic-tenant", "inc-synth-01", 1, raw_doc, None, j_sha),
            )
            conn.commit()
            conn.close()

            with patch.object(lab, "DEFAULT_INCIDENT_DB", db_file):
                out = lab.lab_incident_evidence()
            self.assertTrue(out.get("ok"))
            self.assertEqual(out.get("status"), "EVIDENCE_FOUND")
            self.assertTrue(out.get("journal_chain_valid"))
            self.assertTrue(out.get("qwen_inference_evidenced"))
            self.assertEqual(out["qwen_inference"]["request_id"], "chatcmpl-test-123")
            self.assertEqual(out["qwen_inference"]["usage"]["total_tokens"], 80)
            self.assertTrue(out["persistence_and_ack"]["persisted_in_sqlite"])
            self.assertTrue(out["persistence_and_ack"]["ack_recorded"])
            serialized = json.dumps(out)
            self.assertNotIn("DO_NOT_LEAK", serialized)
            self.assertNotIn("SENSITIVE_TEXT_MUST_NOT_APPEAR", serialized)


if __name__ == "__main__":
    unittest.main()