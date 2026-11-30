"""Register governed AWS MSP lab capabilities for capability_search / invoke."""

from __future__ import annotations

from typing import Any, Callable

from inneros_core_runtime import aws_msp_lab_plane as aws_lab
from inneros_core_runtime.capability_gateway import register_capability

_REGISTERED = False


def _manifest(
    capability_id: str,
    *,
    title: str,
    description: str,
    keywords: list[str],
    mode: str,
    risk_class: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
    required_scopes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "capability_id": capability_id,
        "version": "1.0.0",
        "title": title,
        "domain": "aws_msp",
        "risk_class": risk_class,
        "mode": mode,
        "description": description,
        "keywords": keywords
        + [
            "aws",
            "msp",
            "cloudformation",
            "sqs",
            "cloudwatch",
            "synthetic lab",
            "inneros autonomous",
            "amd",
        ],
        "parameters_schema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
        },
        "required_scopes": required_scopes or ["ralfia:read"],
        "execution_node_hint": "ralfiia-amd",
    }


def _handler(fn: Callable[..., dict[str, Any]]) -> Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]:
    def _wrapped(parameters: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        return fn(**parameters)

    return _wrapped


def register_aws_msp_lab_capabilities() -> int:
    global _REGISTERED
    if _REGISTERED:
        return 6
    specs: list[tuple[dict[str, Any], Callable[..., dict[str, Any]]]] = [
        (
            _manifest(
                "aws_msp.lab_status.v1",
                title="AWS MSP lab stack status",
                description="Read-only CloudFormation status for the fixed inneros-msp-lab stack in account 202111353246.",
                keywords=["status", "stack", "cloudformation"],
                mode="read_only",
                risk_class="low",
                properties={},
            ),
            _handler(aws_lab.lab_status),
        ),
        (
            _manifest(
                "aws_msp.lab_validate.v1",
                title="AWS MSP lab template validate",
                description="Validate the allowlisted CloudFormation template and STS identity; no stack mutation.",
                keywords=["validate", "template", "cloudformation"],
                mode="read_only",
                risk_class="low",
                properties={},
            ),
            _handler(aws_lab.lab_validate),
        ),
        (
            _manifest(
                "aws_msp.lab_outputs.v1",
                title="AWS MSP lab stack outputs",
                description="Read stack outputs (SQS URL/ARN, rule ARN) for the governed lab stack.",
                keywords=["outputs", "sqs", "queue"],
                mode="read_only",
                risk_class="low",
                properties={},
            ),
            _handler(aws_lab.lab_outputs),
        ),
        (
            _manifest(
                "aws_msp.lab_sqs_preflight.v1",
                title="AWS MSP SQS preflight",
                description="Bounded SQS/STS preflight via hackathon sqs_pull_once.py on AMD; no Bedrock.",
                keywords=["sqs", "preflight", "queue poll"],
                mode="read_only",
                risk_class="low",
                properties={},
            ),
            _handler(aws_lab.lab_sqs_preflight),
        ),
        (
            _manifest(
                "aws_msp.lab_deploy.v1",
                title="AWS MSP lab deploy (gated)",
                description="Create only the allowlisted lab stack; requires owner host approval on AMD node.",
                keywords=["deploy", "cloudformation", "create stack"],
                mode="gated_mutation",
                risk_class="high",
                properties={"approval_id": {"type": "string"}},
                required=["approval_id"],
                required_scopes=["ralfia:agents"],
            ),
            _handler(aws_lab.lab_deploy),
        ),
        (
            _manifest(
                "aws_msp.lab_trigger.v1",
                title="AWS MSP synthetic metric trigger",
                description="Emit one InnerOS/MSPLab SyntheticIncident metric; requires owner approval.",
                keywords=["trigger", "cloudwatch", "synthetic", "alarm"],
                mode="gated_mutation",
                risk_class="medium",
                properties={"approval_id": {"type": "string"}},
                required=["approval_id"],
                required_scopes=["ralfia:agents"],
            ),
            _handler(aws_lab.lab_trigger),
        ),
    ]
    for manifest, handler in specs:
        register_capability(manifest, handler)
    _REGISTERED = True
    return len(specs)