"""Bounded AWS MSP lab security regressions; offline only, no cloud writes."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import aws_msp_lab_plane as lab


def template():
    sub = {"Fn::Sub": "${QueuePrefix}-lab-alarm"}
    return {
        "Parameters": {"QueuePrefix": {"Default": lab.QUEUE_PREFIX}},
        "Resources": {
            "AlarmDeadLetterQueue": {
                "Type": "AWS::SQS::Queue",
                "Properties": {"SqsManagedSseEnabled": True},
            },
            "AlarmEventsQueue": {
                "Type": "AWS::SQS::Queue",
                "Properties": {"SqsManagedSseEnabled": True},
            },
            "AlarmStateEventRule": {
                "Type": "AWS::Events::Rule",
                "Properties": {
                    "Name": {"Fn::Sub": "${QueuePrefix}-alarm-rule"},
                    "EventPattern": {
                        "source": ["aws.cloudwatch"],
                        "detail-type": ["CloudWatch Alarm State Change"],
                        "detail": {"state": {"value": ["ALARM"]}, "alarmName": [sub]},
                    },
                },
            },
            "AlarmQueuePolicy": {"Type": "AWS::SQS::QueuePolicy"},
            "SyntheticDemoAlarm": {
                "Type": "AWS::CloudWatch::Alarm",
                "Properties": {
                    "AlarmName": sub,
                    "Namespace": "InnerOS/MSPLab",
                    "ActionsEnabled": False,
                },
            },
        },
    }


class FakeClientError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


class AWSMSPBoundaries(unittest.TestCase):
    def setUp(self):
        self.cfn = MagicMock()
        self.cw = MagicMock()
        self.session = MagicMock()
        self.session.client.side_effect = lambda name, **kw: {
            "cloudformation": self.cfn,
            "cloudwatch": self.cw,
        }[name]
        self.boto = patch.object(lab, "_boto_session", return_value=(self.session, MagicMock()))
        self.host = patch.object(lab, "_on_amd_host", return_value=True)
        self.sts = patch.object(lab, "_sts_identity", return_value={
            "ok": True, "account": lab.EXPECTED_ACCOUNT, "principal_type": "iam_user"
        })
        self.template = patch.object(lab, "_load_template_body", return_value=json.dumps(template()))
        for item in (self.boto, self.host, self.sts, self.template):
            item.start()
            self.addCleanup(item.stop)

    def test_reject_resource_type_replacement_or_missing_resource(self):
        doc = template()
        self.assertTrue(lab._validate_template_resources(doc)["ok"])
        doc["Resources"]["AlarmEventsQueue"]["Type"] = "AWS::IAM::Role"
        self.assertEqual(lab._validate_template_resources(doc)["error"],
                         "template_resource_type_mismatch")
        doc = template()
        del doc["Resources"]["SyntheticDemoAlarm"]
        self.assertIn("SyntheticDemoAlarm", lab._validate_template_resources(doc)["missing"])

    def test_no_production_wide_alarm_rule(self):
        doc = template()
        doc["Resources"]["AlarmStateEventRule"]["Properties"]["EventPattern"]["detail"].pop("alarmName")
        self.assertEqual(lab._validate_template_resources(doc)["error"],
                         "synthetic_template_contract_mismatch")
        doc = template()
        doc["Transform"] = "AWS::Include"
        self.assertFalse(lab._validate_template_resources(doc)["ok"])

    def test_template_digest_fails_closed(self):
        self.template.stop()
        with TemporaryDirectory() as path:
            root = Path(path)
            filename = root / lab.ALLOWED_TEMPLATE_REL
            filename.parent.mkdir(parents=True)
            filename.write_text('{"Resources": {}}')
            # Simulate a legitimate package root; otherwise the path-escape
            # guard correctly rejects the fixture before testing its digest.
            with patch.object(lab, "APPROVED_TEMPLATE_PATH", filename), patch.object(
                lab, "__file__", str(root / "aws_msp_lab_plane.py")
            ):
                with self.assertRaisesRegex(ValueError, "approved_template_digest_mismatch"):
                    lab._load_template_body()

    def test_packaged_template_is_exact_reviewed_five_resource_manifest(self):
        self.template.stop()
        verified = json.loads(lab._load_template_body())
        self.assertTrue(lab._validate_template_resources(verified)["ok"])
        self.assertEqual(set(verified["Resources"]), lab.ALLOWED_RESOURCES)

    def test_environment_labels_cannot_spoof_amd_identity(self):
        self.host.stop()
        with patch.object(lab.socket, "gethostname", return_value="intel-host"), patch.dict(
            os.environ, {"RALFIA_NODE": "amd", "RALFIA_LAN_IP": "192.168.1.5"}
        ):
            self.assertFalse(lab._on_amd_host())
        with patch.object(lab.socket, "gethostname", return_value="ralfiia-amd.example.com"):
            self.assertTrue(lab._on_amd_host())

    def test_missing_owner_scope_is_rejected_without_mongo_write(self):
        with patch.object(lab.lep, "validate_host_approval", return_value={
            "ok": True,
            "scope": {
                "action": "aws_msp.lab_deploy",
                "project_id": lab.ALLOWED_REPOSITORY,
                "node": "amd",
            },
        }) as check:
            result = lab._require_deploy_approval("hostap_test", "lab_deploy")
        self.assertEqual(result["error"], "owner_approval_scope_incomplete")
        self.assertEqual(check.call_args.kwargs["repo"], lab.ALLOWED_REPOSITORY)

    def test_trigger_refuses_incomplete_stack(self):
        self.cfn.describe_stacks.return_value = {
            "Stacks": [{"StackStatus": "CREATE_IN_PROGRESS", "Outputs": []}]
        }
        with patch.object(lab, "_require_deploy_approval", return_value={"ok": True}):
            result = lab.lab_trigger(approval_id="hostap_approved")
        self.assertEqual(result["error"], "lab_stack_not_ready")
        self.cw.put_metric_data.assert_not_called()

    def test_sqs_preflight_rejects_unexpected_queue_url(self):
        self.cfn.describe_stacks.return_value = {
            "Stacks": [{
                "StackStatus": "CREATE_COMPLETE",
                "Outputs": [
                    {"OutputKey": "AlarmQueueUrl", "OutputValue": "https://untrusted.example/queue"},
                    {"OutputKey": "SyntheticDemoAlarmName", "OutputValue": lab.ALARM_NAME},
                ],
            }]
        }
        result = lab.lab_sqs_preflight()
        self.assertEqual(result["error"], "lab_queue_output_mismatch")

    def test_deploy_pins_stack_name_and_queue_prefix(self):
        self.cfn.describe_stacks.side_effect = FakeClientError(
            "Stack does not exist", "ValidationError"
        )
        self.cfn.create_stack.return_value = {"StackId": "arn:example:test"}
        with patch.object(lab, "_require_deploy_approval", return_value={"ok": True}):
            result = lab.lab_deploy(approval_id="hostap_approved")
        self.assertTrue(result["ok"])
        args = self.cfn.create_stack.call_args.kwargs
        self.assertEqual(args["StackName"], lab.ALLOWED_STACK)
        self.assertEqual(args["Parameters"], [
            {"ParameterKey": "QueuePrefix", "ParameterValue": lab.QUEUE_PREFIX}
        ])
        self.assertNotIn("Capabilities", args)
        self.assertNotIn("approval_id", result)

    def test_non_absence_validation_error_never_deploys(self):
        self.cfn.describe_stacks.side_effect = FakeClientError(
            "Input was not valid", "ValidationError"
        )
        with patch.object(lab, "_require_deploy_approval", return_value={"ok": True}):
            result = lab.lab_deploy(approval_id="hostap_approved")
        self.assertFalse(result["ok"])
        self.cfn.create_stack.assert_not_called()

    def test_aws_sdk_errors_redact_messages(self):
        self.cfn.describe_stacks.side_effect = RuntimeError("private_credentials_in_exception")
        result = lab.lab_outputs()
        self.assertFalse(result["ok"])
        self.assertNotIn("private_credentials_in_exception", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
