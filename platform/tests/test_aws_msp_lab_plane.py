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
    @patch.object(lab, "_validate_template_resources", return_value={"ok": True, "resource_names": []})
    @patch.object(lab, "_load_template_body", return_value='{"Resources":{"AlarmEventsQueue":{"Type":"AWS::SQS::Queue"}}}')
    @patch.object(lab, "_boto_session")
    def test_lab_status_not_found(self, _boto, _tmpl, _valid, _sts, _host) -> None:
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

        hits = capability_search("aws msp lab", max_results=20)
        results = hits if isinstance(hits, list) else hits.get("capabilities", [])
        ids = {h.get("capability_id") for h in results}
        self.assertIn("aws_msp.lab_status.v1", ids)


if __name__ == "__main__":
    unittest.main()