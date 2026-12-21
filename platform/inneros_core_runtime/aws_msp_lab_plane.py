"""Governed AWS MSP synthetic lab plane — no arbitrary shell or AWS CLI strings.

Runs on AMD (.5); Intel MCP delegates via SSH runner when needed.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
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
        "transport_status",
        "consume_once",
        "incident_evidence",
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
CONSUMER_AWS_PROFILE = os.getenv("INNEROS_MSP_CONSUMER_AWS_PROFILE", "inneros-msp-consumer").strip()
PLATFORM_ROOT = Path(
    os.getenv("INNEROS_PLATFORM_ROOT", "/home/rlopez/inneros/inneros_core/platform")
)

METRIC_NAMESPACE = "InnerOS/MSPLab"
METRIC_NAME = "SyntheticIncident"
QUEUE_PREFIX = "inneros-msp-lab2026"
ALARM_NAME = f"{QUEUE_PREFIX}-lab-alarm"
RULE_NAME = f"{QUEUE_PREFIX}-alarm-rule"
QUEUE_NAME = f"{QUEUE_PREFIX}-alarm-events"
EXPECTED_QUEUE_ARN = f"arn:aws:sqs:{EXPECTED_REGION}:{EXPECTED_ACCOUNT}:{QUEUE_NAME}"
EXPECTED_QUEUE_URL = (
    f"https://sqs.{EXPECTED_REGION}.amazonaws.com/{EXPECTED_ACCOUNT}/{QUEUE_NAME}"
)
EXPECTED_CONSUMER_ROLE_NAME = "InnerOSMSPLabConsumerRole"
EXPECTED_CONSUMER_ROLE_ARN = f"arn:aws:iam::{EXPECTED_ACCOUNT}:role/{EXPECTED_CONSUMER_ROLE_NAME}"
EXPECTED_CONSUMER_ROLE_PREFIX = (
    f"arn:aws:sts::{EXPECTED_ACCOUNT}:assumed-role/{EXPECTED_CONSUMER_ROLE_NAME}/"
)
CONSUMER_POLICY_REL = "infra/aws/msp-lab-consumer-policy.json"
CONSUMER_REQUIRED_ACTIONS = (
    "sqs:GetQueueAttributes",
    "sqs:ReceiveMessage",
    "sqs:DeleteMessage",
)
LOCAL_QWEN_ENDPOINT = "http://127.0.0.1:8000/v1/chat/completions"
LOCAL_QWEN_MODEL = "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"
DEFAULT_INCIDENT_DB = Path(
    os.getenv(
        "INNEROS_MSP_INCIDENT_DB",
        str(Path.home() / ".local" / "state" / "inneros-msp" / "lab_incident_journal.sqlite3"),
    )
)
AWS_CONFIG_PATH = Path(os.getenv("AWS_CONFIG_FILE", str(Path.home() / ".aws" / "config")))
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
_SAFE_INT_USAGE_KEYS = frozenset({"prompt_tokens", "completion_tokens", "total_tokens"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact(payload: Any) -> Any:
    if isinstance(payload, dict):
        out: dict[str, Any] = {}
        for k, v in payload.items():
            kl = str(k).lower()
            if kl in _SAFE_INT_USAGE_KEYS and type(v) is int:
                out[k] = v
            elif any(s in kl for s in _SECRET_KEYS):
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


def _consumer_profile_configured() -> bool:
    """Read-only check whether the dedicated least-privilege consumer profile exists."""
    if not CONSUMER_AWS_PROFILE or CONSUMER_AWS_PROFILE == DEFAULT_AWS_PROFILE:
        return False
    cfg_path = AWS_CONFIG_PATH
    if not cfg_path.is_file() or cfg_path.is_symlink():
        return False
    parser = configparser.RawConfigParser()
    try:
        parser.read(cfg_path, encoding="utf-8")
    except Exception:
        return False
    return parser.has_section(f"profile {CONSUMER_AWS_PROFILE}")


def _consumer_boto_session():
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError("boto3_unavailable") from exc
    cfg = Config(
        connect_timeout=5,
        read_timeout=30,
        retries={"mode": "standard", "total_max_attempts": 1},
    )
    if not CONSUMER_AWS_PROFILE or CONSUMER_AWS_PROFILE == DEFAULT_AWS_PROFILE:
        raise RuntimeError("consumer_profile_not_distinct")
    return boto3.Session(region_name=EXPECTED_REGION, profile_name=CONSUMER_AWS_PROFILE), cfg


def _blocked_iam_payload(reason: str, *, approval_consumed: bool = False) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "BLOCKED_IAM",
        "error": "consumer_iam_required",
        "reason": reason,
        "required_aws_profile": CONSUMER_AWS_PROFILE,
        "expected_role_arn": EXPECTED_CONSUMER_ROLE_ARN,
        "required_policy_path": CONSUMER_POLICY_REL,
        "required_actions": list(CONSUMER_REQUIRED_ACTIONS),
        "required_resource_arn": EXPECTED_QUEUE_ARN,
        "required_region": EXPECTED_REGION,
        "fallback_refused": "deployer_and_operator_roles_forbidden_for_sqs_consumption",
        "owner_approval_consumed": approval_consumed,
    }


def _consumer_sts_identity(session: Any) -> dict[str, Any]:
    """Verify dedicated least-privilege consumer role; never accept deployer/operator/static keys."""
    try:
        identity = session.client("sts").get_caller_identity()
    except Exception as exc:
        code = _aws_error_code(exc) or type(exc).__name__
        return _blocked_iam_payload(f"consumer_sts_failed:{code}")
    account = str(identity.get("Account") or "")
    arn = str(identity.get("Arn") or "")
    if account != EXPECTED_ACCOUNT:
        return _blocked_iam_payload("consumer_account_mismatch")
    if arn.endswith(":root") or ":root" in arn.split("/")[-1]:
        return _blocked_iam_payload("consumer_root_principal_denied")
    if not arn.startswith(EXPECTED_CONSUMER_ROLE_PREFIX):
        return _blocked_iam_payload("dedicated_consumer_role_required")
    credentials = session.get_credentials()
    if credentials is None or credentials.method != "custom-process":
        return _blocked_iam_payload("consumer_keyless_temporary_provider_required")
    if not credentials.get_frozen_credentials().token:
        return _blocked_iam_payload("consumer_temporary_session_required")
    return {
        "ok": True,
        "account": account,
        "principal_type": "assumed_role",
        "principal_arn": arn,
        "aws_profile": CONSUMER_AWS_PROFILE,
        "provider_type": credentials.method,
        "region": EXPECTED_REGION,
    }


def _sanitize_reason(reason: Any) -> str:
    txt = str(reason or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"arn:aws:[A-Za-z0-9:_/\-]+", "[REDACTED_ARN]", txt)
    txt = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[REDACTED_IP]", txt)
    txt = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", txt)
    txt = " ".join(txt.split())
    return txt[:240]


def _encode_canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _verify_incident_evidence_chain(document: dict[str, Any]) -> bool:
    evidence = document.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return False
    previous_hash = None
    for entry in evidence:
        if (
            not isinstance(entry, dict)
            or entry.get("incident_id") != document.get("incident_id")
            or entry.get("tenant") != document.get("tenant")
        ):
            return False
        if entry.get("prev_sha256") != previous_hash:
            return False
        record = {k: v for k, v in entry.items() if k != "sha256"}
        digest = hashlib.sha256(_encode_canonical(record).encode("utf-8")).hexdigest()
        if entry.get("sha256") != digest:
            return False
        previous_hash = digest
    return True


def _inspect_incident_journal_ro(db_path: Path | None = None) -> dict[str, Any]:
    """Strictly read-only sanitized inspection of the private SQLite incident journal."""
    target = db_path if db_path is not None else DEFAULT_INCIDENT_DB
    if not target.is_absolute() or target.is_symlink() or any(p.is_symlink() for p in target.parents):
        return {"ok": False, "error": "invalid_journal_path"}
    if not target.exists():
        return {
            "ok": True,
            "status": "EMPTY",
            "journal_exists": False,
            "journal_chain_valid": None,
            "incident_count": 0,
            "journal_rows": 0,
            "latest_incident": None,
            "qwen_inference_evidenced": False,
            "qwen_inference": None,
            "persistence_and_ack": {
                "persisted_in_sqlite": False,
                "evidence_chain_valid": None,
                "ack_recorded": False,
            },
            "note": "journal_not_found_and_not_created",
        }
    if not target.is_file():
        return {"ok": False, "error": "journal_not_regular_file"}

    conn = None
    try:
        uri = f"file:{target}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5)
        rows = conn.execute(
            "SELECT sequence, tenant, incident_id, revision, document, previous_sha256, sha256 "
            "FROM incident_journal ORDER BY sequence"
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return {
                "ok": True,
                "status": "EMPTY",
                "journal_exists": True,
                "journal_chain_valid": True,
                "incident_count": 0,
                "journal_rows": 0,
                "latest_incident": None,
                "qwen_inference_evidenced": False,
                "qwen_inference": None,
                "persistence_and_ack": {
                    "persisted_in_sqlite": False,
                    "evidence_chain_valid": None,
                    "ack_recorded": False,
                },
            }
        return {"ok": False, "error": "journal_read_failed", "code": type(exc).__name__}
    except Exception as exc:
        return {"ok": False, "error": "journal_read_failed", "code": type(exc).__name__}
    finally:
        if conn is not None:
            conn.close()

    if not rows:
        return {
            "ok": True,
            "status": "EMPTY",
            "journal_exists": True,
            "journal_chain_valid": True,
            "incident_count": 0,
            "journal_rows": 0,
            "latest_incident": None,
            "qwen_inference_evidenced": False,
            "qwen_inference": None,
            "persistence_and_ack": {
                "persisted_in_sqlite": False,
                "evidence_chain_valid": None,
                "ack_recorded": False,
            },
        }

    latest_by_key: dict[tuple[str, str], tuple[int, str, dict[str, Any], int]] = {}
    journal_chain_valid = True
    latest_seq = -1
    latest_key: tuple[str, str] | None = None

    for seq, tenant, ident, revision, raw_doc, prev_sha, sha in rows:
        try:
            doc = json.loads(raw_doc)
        except Exception:
            journal_chain_valid = False
            continue
        key = (str(tenant), str(ident))
        prev_entry = latest_by_key.get(key)
        exp_rev = (prev_entry[0] + 1) if prev_entry else 1
        exp_prev = prev_entry[1] if prev_entry else None
        expected_sha = hashlib.sha256(
            _encode_canonical(
                {
                    "tenant": tenant,
                    "incident_id": ident,
                    "revision": revision,
                    "document": doc,
                    "previous_sha256": prev_sha,
                }
            ).encode("utf-8")
        ).hexdigest()
        if (
            doc.get("tenant") != tenant
            or doc.get("incident_id") != ident
            or revision != exp_rev
            or prev_sha != exp_prev
            or sha != expected_sha
            or not _verify_incident_evidence_chain(doc)
        ):
            journal_chain_valid = False
        latest_by_key[key] = (int(revision), str(sha), doc, int(seq))
        if int(seq) > latest_seq:
            latest_seq = int(seq)
            latest_key = key

    assert latest_key is not None
    rev, journal_sha, doc, _seq = latest_by_key[latest_key]
    evidence = doc.get("evidence") if isinstance(doc.get("evidence"), list) else []
    ev_chain_valid = _verify_incident_evidence_chain(doc)

    # Extract strictly sanitized event receipts (zero raw payload, prompt, or answer text)
    sanitized_events: list[dict[str, Any]] = []
    qwen_info: dict[str, Any] | None = None
    source_meta: dict[str, Any] = {}
    for entry in evidence:
        if not isinstance(entry, dict):
            continue
        ev_name = str(entry.get("event") or "")
        sanitized_events.append(
            {
                "event": ev_name,
                "at": entry.get("at"),
                "sha256": entry.get("sha256"),
            }
        )
        details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
        if ev_name == "local_diagnosis":
            safe_usage: dict[str, int] = {}
            raw_usage = details.get("usage")
            if isinstance(raw_usage, dict):
                for ukey in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    if isinstance(raw_usage.get(ukey), int):
                        safe_usage[ukey] = raw_usage[ukey]
            qwen_info = {
                "at": entry.get("at"),
                "available": bool(details.get("available")),
                "model_id": details.get("model_id"),
                "model_reported": details.get("model_reported"),
                "request_id": details.get("request_id"),
                "response_id_reported": details.get("response_id_reported"),
                "summary_sha256": details.get("summary_sha256"),
                "latency_ms": details.get("latency_ms"),
                "provider_verified": details.get("provider_verified"),
                "input_mode": details.get("input_mode"),
                "usage": safe_usage,
            }
        elif ev_name == "source_projected":
            for skey in ("source", "queue_ref_sha256", "message_id_sha256", "alarm_hash"):
                if details.get(skey) is not None:
                    source_meta[skey] = details[skey]

    event_names = [e["event"] for e in sanitized_events]
    qwen_evidenced = bool(
        qwen_info
        and qwen_info.get("available")
        and qwen_info.get("summary_sha256")
        and qwen_info.get("provider_verified") == "local_http_200"
    )
    ack_recorded = bool(
        ev_chain_valid
        and journal_chain_valid
        and any(name in event_names for name in ("awaiting_approval", "local_diagnosis"))
    )

    return {
        "ok": True,
        "status": "EVIDENCE_FOUND" if journal_chain_valid and ev_chain_valid else "INTEGRITY_FAILED",
        "journal_exists": True,
        "journal_chain_valid": journal_chain_valid,
        "incident_count": len(latest_by_key),
        "journal_rows": len(rows),
        "latest_incident": {
            "incident_id": doc.get("incident_id"),
            "tenant": doc.get("tenant"),
            "category": doc.get("category"),
            "status": doc.get("status"),
            "approval": doc.get("approval"),
            "revision": rev,
            "journal_sha256": journal_sha,
            "latest_receipt_at": sanitized_events[-1]["at"] if sanitized_events else None,
            "evidence_receipt_count": len(sanitized_events),
            "events": sanitized_events,
            "source_metadata": source_meta,
        },
        "qwen_inference_evidenced": qwen_evidenced,
        "qwen_inference": qwen_info,
        "persistence_and_ack": {
            "persisted_in_sqlite": True,
            "evidence_chain_valid": ev_chain_valid,
            "ack_recorded": ack_recorded,
        },
    }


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


def _validate_owner_approval(approval_id: str, action: str) -> dict[str, Any]:
    """Read-only validation of an exact-scoped owner host approval without consuming it."""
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
    return {"ok": True, "full_action": full_action}


def _consume_owner_approval(approval_id: str, full_action: str) -> dict[str, Any]:
    """Atomically mark a validated single-use owner approval consumed to prevent replay."""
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


def _require_deploy_approval(approval_id: str, action: str) -> dict[str, Any]:
    """Consume one precisely scoped real owner grant atomically before AWS writes."""
    valid = _validate_owner_approval(approval_id, action)
    if not valid.get("ok"):
        return valid
    return _consume_owner_approval(approval_id, valid["full_action"])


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
        if act == "incident_evidence":
            unexpected = sorted(set(params) - set())
            if unexpected:
                base.update({"ok": False, "error": "unexpected_parameters_denied", "unexpected": unexpected})
                return _redact(base)
            report = _inspect_incident_journal_ro()
            base.update(report)
            return _redact(base)

        if act == "consume_once":
            unexpected = sorted(set(params) - {"approval_id"})
            if unexpected:
                base.update({"ok": False, "error": "unexpected_parameters_denied", "unexpected": unexpected})
                return _redact(base)
            approval_id = str(params.get("approval_id") or "")
            valid = _validate_owner_approval(approval_id, "lab_consume_once")
            if not valid.get("ok"):
                base.update(valid)
                return _redact(base)
            # Verify dedicated least-privilege consumer IAM BEFORE consuming single-use approval.
            if not _consumer_profile_configured():
                base.update(_blocked_iam_payload("consumer_profile_not_configured", approval_consumed=False))
                return _redact(base)
            try:
                c_session, _c_cfg = _consumer_boto_session()
            except Exception as exc:
                base.update(
                    _blocked_iam_payload(
                        f"consumer_session_unavailable:{_aws_error_code(exc) or type(exc).__name__}",
                        approval_consumed=False,
                    )
                )
                return _redact(base)
            c_id = _consumer_sts_identity(c_session)
            if not c_id.get("ok"):
                base.update(c_id)
                return _redact(base)

            script = DEFAULT_REPO_ROOT / "scripts" / "sqs_pull_once.py"
            if not script.is_file() or script.is_symlink():
                base.update({"ok": False, "error": "sqs_script_missing", "owner_approval_consumed": False})
                return _redact(base)

            consumed = _consume_owner_approval(approval_id, valid["full_action"])
            if not consumed.get("ok"):
                base.update(consumed)
                return _redact(base)

            db_path = DEFAULT_INCIDENT_DB
            if not db_path.is_absolute() or db_path.is_symlink() or any(p.is_symlink() for p in db_path.parents):
                base.update({"ok": False, "error": "invalid_journal_path", "owner_approval_consumed": True})
                return _redact(base)
            db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(db_path.parent, 0o700)

            clean_env = {
                k: v
                for k, v in os.environ.items()
                if k not in {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"}
            }
            clean_env.update(
                {
                    "AWS_ACCOUNT_ID_EXPECTED": EXPECTED_ACCOUNT,
                    "AWS_REGION": EXPECTED_REGION,
                    "AWS_DEFAULT_REGION": EXPECTED_REGION,
                    "AWS_PROFILE": CONSUMER_AWS_PROFILE,
                    "AWS_EC2_METADATA_DISABLED": "true",
                    "INNEROS_MSP_SQS_URL": EXPECTED_QUEUE_URL,
                    "INNEROS_MSP_TENANT": "synthetic-tenant",
                    "INNEROS_MSP_AWS_MODE": "disabled",
                    "INNEROS_MSP_ENABLE_SQS_POLL": "YES",
                    "INNEROS_MSP_INCIDENT_DB": str(db_path),
                    "QWEN_MODEL": LOCAL_QWEN_MODEL,
                    "QWEN_BASE_URL": LOCAL_QWEN_ENDPOINT,
                }
            )
            proc = subprocess.run(
                [sys.executable, str(script), "--poll-once"],
                cwd=str(DEFAULT_REPO_ROOT),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=110,
                check=False,
            )
            try:
                body = json.loads(proc.stdout)
            except json.JSONDecodeError:
                body = {"parse_error": True}
            if body.get("status") == "BLOCKED" and str(body.get("reason") or "") in {
                "ClientError",
                "AccessDeniedException",
                "AccessDenied",
            }:
                base.update(_blocked_iam_payload(f"sqs_consume_denied:{body.get('reason')}", approval_consumed=True))
                base["identity"] = c_id
                base["exit_code"] = proc.returncode
                return _redact(base)
            base.update(
                {
                    "ok": proc.returncode == 0 and body.get("status") == "PASS",
                    "status": body.get("status") or ("PASS" if proc.returncode == 0 else "FAILED"),
                    "consume_result": _redact(body),
                    "identity": c_id,
                    "model": LOCAL_QWEN_MODEL,
                    "bedrock_enabled": False,
                    "owner_approval_consumed": True,
                    "exit_code": proc.returncode,
                }
            )
            return _redact(base)

        if act == "transport_status":
            unexpected = sorted(set(params) - set())
            if unexpected:
                base.update({"ok": False, "error": "unexpected_parameters_denied", "unexpected": unexpected})
                return _redact(base)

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

        if act in {"status", "validate", "deploy", "outputs", "trigger", "sqs_preflight", "transport_status"}:
            template_text = _load_template_body()
            template = json.loads(template_text)
            tmpl_check = _validate_template_resources(template)
            if not tmpl_check.get("ok"):
                base.update(tmpl_check)
                return _redact(base)

        cfn = session.client("cloudformation", config=cfg)
        cw = session.client("cloudwatch", config=cfg)

        if act == "transport_status":
            partial_errors: dict[str, str] = {}
            alarm_info: dict[str, Any] = {"alarm_name": ALARM_NAME, "found": False}
            try:
                alarms = cw.describe_alarms(AlarmNames=[ALARM_NAME]).get("MetricAlarms") or []
                if alarms:
                    a = alarms[0]
                    updated = a.get("StateUpdatedTimestamp")
                    alarm_info = {
                        "alarm_name": a.get("AlarmName") or ALARM_NAME,
                        "found": True,
                        "state_value": a.get("StateValue"),
                        "state_updated_timestamp": updated.isoformat() if hasattr(updated, "isoformat") else str(updated or ""),
                        "state_reason_summary": _sanitize_reason(a.get("StateReason")),
                        "actions_enabled": bool(a.get("ActionsEnabled")),
                    }
            except Exception as exc:
                partial_errors["cloudwatch"] = _aws_error_code(exc) or type(exc).__name__

            eb_info: dict[str, Any] = {"rule_name": RULE_NAME, "found": False}
            try:
                eb = session.client("events", config=cfg)
                rule = eb.describe_rule(Name=RULE_NAME)
                targets_raw = eb.list_targets_by_rule(Rule=RULE_NAME).get("Targets") or []
                safe_targets = [
                    {"id": str(t.get("Id") or ""), "arn": str(t.get("Arn") or "")}
                    for t in targets_raw
                    if isinstance(t, dict)
                ]
                eb_info = {
                    "rule_name": rule.get("Name") or RULE_NAME,
                    "found": True,
                    "state": rule.get("State"),
                    "arn": rule.get("Arn"),
                    "target_count": len(safe_targets),
                    "queue_target_matched": any(t["arn"] == EXPECTED_QUEUE_ARN for t in safe_targets),
                    "targets": safe_targets,
                }
            except Exception as exc:
                partial_errors["eventbridge"] = _aws_error_code(exc) or type(exc).__name__

            sqs_info: dict[str, Any] = {"queue_arn": EXPECTED_QUEUE_ARN, "found": False}
            try:
                sqs = session.client("sqs", config=cfg)
                attrs = sqs.get_queue_attributes(
                    QueueUrl=EXPECTED_QUEUE_URL,
                    AttributeNames=[
                        "QueueArn",
                        "SqsManagedSseEnabled",
                        "KmsMasterKeyId",
                        "RedrivePolicy",
                        "ApproximateNumberOfMessages",
                        "ApproximateNumberOfMessagesNotVisible",
                        "ApproximateNumberOfMessagesDelayed",
                        "LastModifiedTimestamp",
                    ],
                ).get("Attributes") or {}
                q_arn = str(attrs.get("QueueArn") or "")
                if q_arn != EXPECTED_QUEUE_ARN:
                    partial_errors["sqs"] = "queue_arn_mismatch"
                else:
                    dlq_ok = False
                    max_recv = None
                    try:
                        redrive = json.loads(attrs.get("RedrivePolicy") or "{}")
                        dlq_arn = str(redrive.get("deadLetterTargetArn") or "")
                        dlq_ok = dlq_arn.startswith(f"arn:aws:sqs:{EXPECTED_REGION}:{EXPECTED_ACCOUNT}:")
                        max_recv = int(redrive["maxReceiveCount"]) if "maxReceiveCount" in redrive else None
                    except Exception:
                        dlq_ok = False
                    sqs_info = {
                        "queue_arn": q_arn,
                        "queue_ref_sha256": hashlib.sha256(q_arn.encode("utf-8")).hexdigest(),
                        "found": True,
                        "sqs_managed_sse_enabled": str(attrs.get("SqsManagedSseEnabled", "")).lower() == "true",
                        "kms_encrypted": bool(attrs.get("KmsMasterKeyId")),
                        "dlq_configured": dlq_ok,
                        "dlq_max_receive_count": max_recv,
                        "approximate_number_of_messages": int(attrs.get("ApproximateNumberOfMessages", 0)),
                        "approximate_number_of_messages_not_visible": int(attrs.get("ApproximateNumberOfMessagesNotVisible", 0)),
                        "approximate_number_of_messages_delayed": int(attrs.get("ApproximateNumberOfMessagesDelayed", 0)),
                        "last_modified_timestamp": attrs.get("LastModifiedTimestamp"),
                    }
            except Exception as exc:
                partial_errors["sqs"] = _aws_error_code(exc) or type(exc).__name__

            consumer_ready = _consumer_profile_configured()
            base.update(
                {
                    "ok": len(partial_errors) == 0,
                    "read_only": True,
                    "identity": id_proof,
                    "alarm": alarm_info,
                    "eventbridge": eb_info,
                    "sqs": sqs_info,
                    "consumer_iam_readiness": {
                        "status": "CONFIGURED_PROFILE_PRESENT" if consumer_ready else "BLOCKED_IAM",
                        "required_aws_profile": CONSUMER_AWS_PROFILE,
                        "expected_role_arn": EXPECTED_CONSUMER_ROLE_ARN,
                        "required_policy_path": CONSUMER_POLICY_REL,
                        "required_actions": list(CONSUMER_REQUIRED_ACTIONS),
                        "required_resource_arn": EXPECTED_QUEUE_ARN,
                    },
                }
            )
            if partial_errors:
                base["partial_errors"] = partial_errors
            return _redact(base)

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


def lab_transport_status(**kwargs: Any) -> dict[str, Any]:
    return _run_local("transport_status", **kwargs)


def lab_consume_once(approval_id: str = "", **kwargs: Any) -> dict[str, Any]:
    return _run_local("consume_once", approval_id=approval_id, **kwargs)


def lab_incident_evidence(**kwargs: Any) -> dict[str, Any]:
    return _run_local("incident_evidence", **kwargs)


_ACTION_MAP: dict[str, Callable[..., dict[str, Any]]] = {
    "status": lab_status,
    "validate": lab_validate,
    "deploy": lab_deploy,
    "trigger": lab_trigger,
    "outputs": lab_outputs,
    "sqs_preflight": lab_sqs_preflight,
    "transport_status": lab_transport_status,
    "consume_once": lab_consume_once,
    "incident_evidence": lab_incident_evidence,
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