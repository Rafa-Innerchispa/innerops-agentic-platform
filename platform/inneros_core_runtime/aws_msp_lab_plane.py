"""Governed AWS MSP synthetic lab plane — no arbitrary shell or AWS CLI strings.

Runs on AMD (.5); Intel MCP delegates via SSH runner when needed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from inneros_core_runtime import local_execution_plane as lep

CAPABILITY_DOMAIN = "aws_msp"

EXPECTED_ACCOUNT = "202111353246"
EXPECTED_REGION = "us-east-1"
ALLOWED_REPOSITORY = "Rafa-Innerchispa/inneros-autonomous-msp"
ALLOWED_STACK = "inneros-msp-lab-20261129"
ALLOWED_TEMPLATE_REL = "infra/aws/cloudwatch-sqs.json"
ALLOWED_RESOURCES = frozenset(
    {
        "AlarmDeadLetterQueue",
        "AlarmEventsQueue",
        "AlarmStateEventRule",
        "AlarmQueuePolicy",
        "SyntheticDemoAlarm",
    }
)
ALLOWED_ACTIONS = frozenset(
    {
        "status",
        "validate",
        "deploy",
        "trigger",
        "outputs",
        "sqs_preflight",
    }
)

DEFAULT_REPO_ROOT = Path(
    os.getenv(
        "INNEROS_MSP_REPO_ROOT",
        "/home/rlopez/inneros/inneros_core/workspaces/inneros-autonomous-msp",
    )
)
AMD_SSH_TARGET = os.getenv("AWS_MSP_AMD_SSH", "rlopez@192.168.1.5")
DEFAULT_AWS_PROFILE = os.getenv("INNEROS_MSP_AWS_PROFILE", "inneros-msp-deployer").strip()
PLATFORM_ROOT = Path(
    os.getenv("INNEROS_PLATFORM_ROOT", "/home/rlopez/inneros/inneros_core/platform")
)

METRIC_NAMESPACE = "InnerOS/MSPLab"
METRIC_NAME = "SyntheticIncident"
QUEUE_PREFIX = "inneros-msp-lab2026"
ALARM_NAME = f"{QUEUE_PREFIX}-lab-alarm"
QUEUE_NAME = f"{QUEUE_PREFIX}-alarm-events"
EXPECTED_QUEUE_URL = (
    f"https://sqs.{EXPECTED_REGION}.amazonaws.com/{EXPECTED_ACCOUNT}/{QUEUE_NAME}"
)
# SHA-256 of the five-resource reviewed template merged in
# Rafa-Innerchispa/inneros-autonomous-msp PR #15. New IaC requires a new review.
EXPECTED_TEMPLATE_SHA256 = "641afdc297d52d9a26ba0cf387193aff45ea4d95633f293a735f3d8a2d33560e"
EXPECTED_RESOURCE_TYPES = {
    "AlarmDeadLetterQueue": "AWS::SQS::Queue",
    "AlarmEventsQueue": "AWS::SQS::Queue",
    "AlarmStateEventRule": "AWS::Events::Rule",
    "AlarmQueuePolicy": "AWS::SQS::QueuePolicy",
    "SyntheticDemoAlarm": "AWS::CloudWatch::Alarm",
}

_SECRET_KEYS = frozenset(
    {"secret", "token", "password", "credential", "accesskey", "sessiontoken", "authorization"}
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact(payload: Any) -> Any:
    if isinstance(payload, dict):
        out: dict[str, Any] = {}
        for k, v in payload.items():
            if any(s in str(k).lower() for s in _SECRET_KEYS):
                out[k] = "[REDACTED]"
            else:
                out[k] = _redact(v)
        return out
    if isinstance(payload, list):
        return [_redact(i) for i in payload]
    if isinstance(payload, str) and len(payload) > 32:
        if re.match(r"^(AKIA|ASIA)[A-Z0-9]{12,}$", payload):
            return "[REDACTED_AWS_KEY]"
    return payload


def _on_amd_host() -> bool:
    # Environment variables are not proof of host identity.
    return socket.gethostname().split(".", 1)[0].lower() == "ralfiia-amd"


# This reviewed, SHA-pinned asset follows the runtime release to Intel/AMD.
# A worktree left on an older hackathon branch cannot break status or deploy.
APPROVED_TEMPLATE_PATH = (
    Path(__file__).resolve().parent / "assets" / "aws_msp_cloudwatch_sqs.json"
)


def _template_path() -> Path:
    path = APPROVED_TEMPLATE_PATH
    if path.is_symlink():
        raise ValueError("packaged_template_symlink_denied")
    if not path.is_file():
        raise FileNotFoundError("approved_packaged_template_missing")
    return path.resolve()


def _load_template_body() -> str:
    path = _template_path()
    try:
        path.relative_to(Path(__file__).resolve().parent)
    except ValueError as exc:
        raise ValueError("template_path_escape") from exc
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED_TEMPLATE_SHA256:
        raise ValueError("approved_template_digest_mismatch")
    return raw.decode("utf-8")


def _validate_template_resources(template: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(template, dict) or "Transform" in template:
        return {"ok": False, "error": "template_invalid_or_transform_denied"}
    resources = template.get("Resources")
    if not isinstance(resources, dict):
        return {"ok": False, "error": "template_resources_invalid"}
    names = set(resources)
    if names != ALLOWED_RESOURCES:
        return {
            "ok": False, "error": "template_resources_not_allowed",
            "missing": sorted(ALLOWED_RESOURCES - names),
            "unexpected": sorted(names - ALLOWED_RESOURCES),
        }
    for logical_id, aws_type in EXPECTED_RESOURCE_TYPES.items():
        if not isinstance(resources[logical_id], dict) or resources[logical_id].get("Type") != aws_type:
            return {"ok": False, "error": "template_resource_type_mismatch", "resource": logical_id}
    rule = resources["AlarmStateEventRule"].get("Properties") or {}
    alarm = resources["SyntheticDemoAlarm"].get("Properties") or {}
    prefix = (template.get("Parameters") or {}).get("QueuePrefix") or {}
    event_pattern = rule.get("EventPattern") or {}
    detail = event_pattern.get("detail") or {}
    if (
        prefix.get("Default") != QUEUE_PREFIX
        or rule.get("Name") != {"Fn::Sub": "${QueuePrefix}-alarm-rule"}
        or event_pattern.get("source") != ["aws.cloudwatch"]
        or event_pattern.get("detail-type") != ["CloudWatch Alarm State Change"]
        or detail.get("state") != {"value": ["ALARM"]}
        or detail.get("alarmName") != [{"Fn::Sub": "${QueuePrefix}-lab-alarm"}]
        or alarm.get("AlarmName") != {"Fn::Sub": "${QueuePrefix}-lab-alarm"}
        or alarm.get("Namespace") != "InnerOS/MSPLab"
        or alarm.get("ActionsEnabled") is not False
    ):
        return {"ok": False, "error": "synthetic_template_contract_mismatch"}
    for queue_name in ("AlarmEventsQueue", "AlarmDeadLetterQueue"):
        if resources[queue_name].get("Properties", {}).get("SqsManagedSseEnabled") is not True:
            return {"ok": False, "error": "lab_queue_encryption_required"}
    return {"ok": True, "resource_names": sorted(names)}


def _sts_identity(session: Any) -> dict[str, Any]:
    try:
        identity = session.client("sts").get_caller_identity()
    except Exception as exc:
        code = _aws_error_code(exc) or type(exc).__name__
        return {"ok": False, "error": "sts_failed", "code": code}
    account = str(identity.get("Account") or "")
    arn = str(identity.get("Arn") or "")
    if account != EXPECTED_ACCOUNT:
        return {"ok": False, "error": "account_mismatch", "account": account, "expected": EXPECTED_ACCOUNT}
    if arn.endswith(":root") or ":root" in arn.split("/")[-1]:
        return {"ok": False, "error": "root_principal_denied"}
    if ":assumed-role/" in arn:
        principal_type = "assumed_role"
    elif ":user/" in arn:
        principal_type = "iam_user"
    else:
        return {"ok": False, "error": "unsupported_principal_type"}
    expected_prefix = f"arn:aws:sts::{EXPECTED_ACCOUNT}:assumed-role/InnerOSMSPLabDeployerRole/"
    if not arn.startswith(expected_prefix):
        return {"ok": False, "error": "limited_deployer_role_required"}
    credentials = session.get_credentials()
    if credentials is None or credentials.method != "custom-process":
        return {"ok": False, "error": "keyless_temporary_provider_required"}
    if not credentials.get_frozen_credentials().token:
        return {"ok": False, "error": "temporary_session_required"}
    return {
        "ok": True,
        "account": account,
        "principal_type": principal_type,
        "principal_arn": arn,
        "aws_profile": DEFAULT_AWS_PROFILE,
        "provider_type": credentials.method,
        "region": EXPECTED_REGION,
    }


def _boto_session():
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError("boto3_unavailable") from exc
    cfg = Config(
        connect_timeout=5,
        read_timeout=30,
        retries={"mode": "standard", "total_max_attempts": 2},
    )
    kwargs: dict[str, Any] = {"region_name": EXPECTED_REGION}
    if DEFAULT_AWS_PROFILE:
        kwargs["profile_name"] = DEFAULT_AWS_PROFILE
    return boto3.Session(**kwargs), cfg


def _aws_error_code(exc: Exception) -> str:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        return str(resp.get("Error", {}).get("Code", "") or "")
    return ""


def _require_action(action: str) -> str:
    act = str(action or "").strip().lower()
    if act not in ALLOWED_ACTIONS:
        raise ValueError(f"action_not_allowed:{act}")
    return act


def _require_deploy_approval(approval_id: str, action: str) -> dict[str, Any]:
    """Consume one precisely scoped real owner grant atomically before AWS writes."""
    if not approval_id:
        return {"ok": False, "error": "owner_approval_required"}
    full_action = f"aws_msp.{action}"
    gate = lep.validate_host_approval(
        approval_id,
        action=full_action,
        repo=ALLOWED_REPOSITORY,
        project_id=ALLOWED_REPOSITORY,
        node="amd",
    )
    if not gate.get("ok"):
        return {"ok": False, "error": "owner_approval_invalid"}
    scope = gate.get("scope") or {}
    if any(scope.get(k) != value for k, value in (
        ("action", full_action),
        ("repo", ALLOWED_REPOSITORY),
        ("project_id", ALLOWED_REPOSITORY),
        ("node", "amd"),
    )):
        return {"ok": False, "error": "owner_approval_scope_incomplete"}
    # validate_host_approval checks expiry. The update prevents any replay.
    try:
        from raphiia_openai import mongo_store
        collection = mongo_store.get_db()[lep.HOST_APPROVALS_COL]
        accepted = collection.update_one(
            {
                "approval_id": approval_id,
                "status": "active",
                "action": full_action,
                "repo": ALLOWED_REPOSITORY,
                "project_id": ALLOWED_REPOSITORY,
                "node": "amd",
            },
            {"$set": {"status": "consumed", "consumed_at": _now(), "consumed_by": "aws_msp_lab"}},
        )
        if accepted.modified_count != 1:
            return {"ok": False, "error": "owner_approval_already_consumed"}
    except Exception:
        return {"ok": False, "error": "owner_approval_consume_failed"}
    return {"ok": True, "owner_approval_consumed": True}


def _delegate_amd(action: str, params: dict[str, Any]) -> dict[str, Any]:
    payload = json.dumps({"action": action, "params": params}, separators=(",", ":"))
    remote = (
        f"cd {PLATFORM_ROOT} && "
        f"PYTHONPATH={PLATFORM_ROOT} "
        f"./venv/bin/python3 -m inneros_core_runtime.aws_msp_lab_plane "
        f"--stdin-json"
    )
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=12", AMD_SSH_TARGET, remote],
        input=payload.encode("utf-8"),
        capture_output=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": "amd_delegate_failed", "exit_code": proc.returncode}
    try:
        return json.loads(proc.stdout.decode("utf-8"))
    except json.JSONDecodeError:
        return {"ok": False, "error": "amd_delegate_bad_json"}


def _run_local(action: str, **params: Any) -> dict[str, Any]:
    act = _require_action(action)
    if not _on_amd_host():
        return _delegate_amd(act, params)

    receipt_id = "awsmsp_" + secrets.token_hex(6)
    base: dict[str, Any] = {
        "ok": False,
        "capability": CAPABILITY_DOMAIN,
        "action": act,
        "execution_id": receipt_id,
        "timestamp": _now(),
        "host": socket.gethostname(),
        "repository": ALLOWED_REPOSITORY,
        "stack_name": ALLOWED_STACK,
    }

    try:
        if act in {"deploy", "trigger"}:
            approval_id = str(params.get("approval_id") or "")
            appr = _require_deploy_approval(approval_id, f"lab_{act}")
            if not appr.get("ok"):
                base.update(appr)
                return _redact(base)

        session, cfg = _boto_session()
        id_proof = _sts_identity(session)
        if not id_proof.get("ok"):
            base.update(id_proof)
            return _redact(base)

        if act in {"status", "validate", "deploy", "outputs", "trigger", "sqs_preflight"}:
            template_text = _load_template_body()
            template = json.loads(template_text)
            tmpl_check = _validate_template_resources(template)
            if not tmpl_check.get("ok"):
                base.update(tmpl_check)
                return _redact(base)

        cfn = session.client("cloudformation", config=cfg)
        cw = session.client("cloudwatch", config=cfg)

        if act == "status":
            try:
                stack = cfn.describe_stacks(StackName=ALLOWED_STACK)["Stacks"][0]
                base.update(
                    {
                        "ok": True,
                        "stack_status": stack.get("StackStatus"),
                        "stack_id": stack.get("StackId"),
                        "identity": id_proof,
                    }
                )
                resources = cfn.list_stack_resources(StackName=ALLOWED_STACK).get("StackResourceSummaries", [])
                base["resources"] = [
                    {"logical_id": r.get("LogicalResourceId"), "type": r.get("ResourceType"), "status": r.get("ResourceStatus")}
                    for r in resources
                    if r.get("LogicalResourceId") in ALLOWED_RESOURCES
                ]
            except Exception as exc:
                code = _aws_error_code(exc)
                if code == "ValidationError" and "does not exist" in str(exc).lower():
                    base.update({"ok": True, "stack_status": "NOT_FOUND", "identity": id_proof})
                else:
                    base.update(
                        {
                            "ok": False,
                            "error": "describe_stack_failed",
                            "code": code,
                            "identity": id_proof,
                        }
                    )
            return _redact(base)

        if act == "validate":
            resp = cfn.validate_template(TemplateBody=template_text)
            base.update(
                {
                    "ok": True,
                    "validate_status": "PASS",
                    "parameters": resp.get("Parameters", []),
                    "identity": id_proof,
                    "template_resources": tmpl_check.get("resource_names", []),
                }
            )
            return _redact(base)

        if act == "outputs":
            stack = cfn.describe_stacks(StackName=ALLOWED_STACK)["Stacks"][0]
            outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}
            base.update({"ok": True, "outputs": _redact(outputs), "stack_status": stack.get("StackStatus")})
            return _redact(base)

        if act == "deploy":
            approval_id = str(params.get("approval_id") or "")
            try:
                cfn.describe_stacks(StackName=ALLOWED_STACK)
                base.update({"ok": False, "error": "stack_already_exists", "hint": "use status/outputs"})
                return _redact(base)
            except Exception as exc:
                code = _aws_error_code(exc)
                if code != "ValidationError" or "does not exist" not in str(exc).lower():
                    raise
            resp = cfn.create_stack(
                StackName=ALLOWED_STACK,
                TemplateBody=template_text,
                Parameters=[{"ParameterKey": "QueuePrefix", "ParameterValue": QUEUE_PREFIX}],
                Tags=[
                    {"Key": "inneros:lab", "Value": "msp-synthetic"},
                    {"Key": "inneros:repository", "Value": ALLOWED_REPOSITORY},
                ],
                OnFailure="ROLLBACK",
            )
            base.update(
                {
                    "ok": True,
                    "stack_id": resp.get("StackId"),
                    "stack_status": "CREATE_IN_PROGRESS",
                    "owner_approval_consumed": True,
                    "identity": id_proof,
                }
            )
            return _redact(base)

        if act == "trigger":
            stack = cfn.describe_stacks(StackName=ALLOWED_STACK)["Stacks"][0]
            if stack.get("StackStatus") not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
                return {**base, "error": "lab_stack_not_ready", "stack_status": stack.get("StackStatus")}
            outputs = {o.get("OutputKey"): o.get("OutputValue") for o in stack.get("Outputs", [])}
            if outputs.get("SyntheticDemoAlarmName") != ALARM_NAME:
                return {**base, "error": "synthetic_alarm_output_mismatch"}
            resources = cfn.list_stack_resources(StackName=ALLOWED_STACK).get("StackResourceSummaries", [])
            if not any(
                r.get("LogicalResourceId") == "SyntheticDemoAlarm"
                and r.get("ResourceType") == "AWS::CloudWatch::Alarm"
                and r.get("PhysicalResourceId") == ALARM_NAME
                and r.get("ResourceStatus") in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
                for r in resources
            ):
                return {**base, "error": "synthetic_alarm_resource_unverified"}
            cw.put_metric_data(
                Namespace=METRIC_NAMESPACE,
                MetricData=[
                    {
                        "MetricName": METRIC_NAME,
                        "Value": 1.0,
                        "Unit": "Count",
                    }
                ],
            )
            base.update({"ok": True, "metric_emitted": True, "namespace": METRIC_NAMESPACE, "metric_name": METRIC_NAME})
            return _redact(base)

        if act == "sqs_preflight":
            stack = cfn.describe_stacks(StackName=ALLOWED_STACK)["Stacks"][0]
            if stack.get("StackStatus") not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
                return {**base, "error": "lab_stack_not_ready"}
            outputs = {o.get("OutputKey"): o.get("OutputValue") for o in stack.get("Outputs", [])}
            if outputs.get("AlarmQueueUrl") != EXPECTED_QUEUE_URL:
                return {**base, "error": "lab_queue_output_mismatch"}
            if outputs.get("SyntheticDemoAlarmName") != ALARM_NAME:
                return {**base, "error": "lab_alarm_output_mismatch"}
            script = DEFAULT_REPO_ROOT / "scripts" / "sqs_pull_once.py"
            if not script.is_file():
                base.update({"ok": False, "error": "sqs_script_missing"})
                return _redact(base)
            env = {
                **os.environ,
                "AWS_ACCOUNT_ID_EXPECTED": EXPECTED_ACCOUNT,
                "AWS_REGION": EXPECTED_REGION,
                "AWS_DEFAULT_REGION": EXPECTED_REGION,
                "AWS_PROFILE": DEFAULT_AWS_PROFILE,
                "INNEROS_MSP_SQS_URL": EXPECTED_QUEUE_URL,
                "INNEROS_MSP_TENANT": "synthetic-tenant",
                "INNEROS_MSP_AWS_MODE": "disabled",
                "INNEROS_MSP_ENABLE_SQS_POLL": "NO",
            }
            proc = subprocess.run(
                [sys.executable, str(script)],
                cwd=str(DEFAULT_REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            try:
                body = json.loads(proc.stdout)
            except json.JSONDecodeError:
                body = {"parse_error": True}
            base.update(
                {
                    "ok": proc.returncode == 0 and body.get("status") == "PASS",
                    "preflight": _redact(body),
                    "exit_code": proc.returncode,
                }
            )
            return _redact(base)

    except Exception as exc:
        base.update({"ok": False, "error": "aws_operation_failed", "code": _aws_error_code(exc) or type(exc).__name__})
        return _redact(base)

    base["error"] = "unhandled_action"
    return _redact(base)


def lab_status(**kwargs: Any) -> dict[str, Any]:
    return _run_local("status", **kwargs)


def lab_validate(**kwargs: Any) -> dict[str, Any]:
    return _run_local("validate", **kwargs)


def lab_deploy(approval_id: str = "", **kwargs: Any) -> dict[str, Any]:
    return _run_local("deploy", approval_id=approval_id, **kwargs)


def lab_trigger(approval_id: str = "", **kwargs: Any) -> dict[str, Any]:
    return _run_local("trigger", approval_id=approval_id, **kwargs)


def lab_outputs(**kwargs: Any) -> dict[str, Any]:
    return _run_local("outputs", **kwargs)


def lab_sqs_preflight(**kwargs: Any) -> dict[str, Any]:
    return _run_local("sqs_preflight", **kwargs)


_ACTION_MAP: dict[str, Callable[..., dict[str, Any]]] = {
    "status": lab_status,
    "validate": lab_validate,
    "deploy": lab_deploy,
    "trigger": lab_trigger,
    "outputs": lab_outputs,
    "sqs_preflight": lab_sqs_preflight,
}


def _cli_main() -> int:
    if "--stdin-json" not in sys.argv:
        print(json.dumps({"ok": False, "error": "cli_requires_stdin_json"}))
        return 2
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        print(json.dumps({"ok": False, "error": "invalid_json"}))
        return 2
    action = str(payload.get("action") or "")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    fn = _ACTION_MAP.get(action)
    if not fn:
        print(json.dumps({"ok": False, "error": "action_not_allowed"}))
        return 2
    print(json.dumps(fn(**params), default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())