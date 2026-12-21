"""Structured technical reports for Codex/Antigravity → ChatGPT delivery.

Preserves full body text; enriches payload for inbox readers and project lookup.
"""
from __future__ import annotations

import copy
import re
from typing import Any

GITHUB_REPO_RE = re.compile(
    r"(?:repo(?:/proyecto)?|repository|proyecto)\s*[:=]?\s*`?(Rafa-Innerchispa/[A-Za-z0-9._-]+)`?",
    re.IGNORECASE,
)
GITHUB_REPO_INLINE = re.compile(r"`(Rafa-Innerchispa/[A-Za-z0-9._-]+)`")
FIELD_LINE = re.compile(
    r"^\s*(correlation_id|project|project_id|repo|related_project|conversation_ref)\s*:\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)

# Ecuador-style thousands: 4.313,9 ms → 4313.9
LATENCY_ES_RE = re.compile(
    r"Latencia:\s*\*?\*?(\d{1,3}(?:\.\d{3})*,\d+|\d+(?:\.\d+)?)\s*ms",
    re.IGNORECASE,
)
LATENCY_PLAIN_RE = re.compile(r"Latencia:\s*\*?\*?([\d.,]+)\s*ms", re.IGNORECASE)
TOKENS_RE = re.compile(
    r"Tokens:\s*\*?\*?(\d+)\s*entrada\s*\+\s*(\d+)\s*salida\s*=\s*(\d+)",
    re.IGNORECASE,
)
REQUEST_ID_RE = re.compile(r"Request ID:\s*`([^`]+)`", re.IGNORECASE)
MODEL_RE = re.compile(r"Modelo:\s*`([^`]+)`", re.IGNORECASE)
SQS_COUNTERS_RE = re.compile(
    r"received=(\d+),\s*ingested=(\d+),\s*deleted=(\d+)(?:,\s*duplicates=(\d+))?",
    re.IGNORECASE,
)
SQLITE_INCIDENTS_RE = re.compile(r"\*\*(\d+)\s*incidente,\s*(\d+)\s*revisiones", re.IGNORECASE)
EXEC_ID_RE = re.compile(r"(exec_[0-9a-f]{10,})", re.IGNORECASE)
CHAIN_BOOL_RE = re.compile(
    r"(journal_chain_valid|evidence_chain_valid)\s*=\s*(true|false)",
    re.IGNORECASE,
)


def _parse_latency_ms(text: str) -> float | None:
    m = LATENCY_ES_RE.search(text) or LATENCY_PLAIN_RE.search(text)
    if not m:
        return None
    raw = m.group(1).strip()
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw and "." not in raw:
        raw = raw.replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_body_chain_bool(text: str, field: str) -> bool | None:
    """Independently parse journal vs evidence flags from markdown/backtick body."""
    want = field.lower()
    for match in CHAIN_BOOL_RE.finditer(text or ""):
        if match.group(1).lower() != want:
            continue
        return _tri_state_bool(match.group(2))
    return None


def _resolve_chain_bool(
    field: str, *, text: str, payload: dict[str, Any]
) -> tuple[bool | None, str | None, bool | None]:
    """Precedence: explicit payload wins; else body; conflicts keep payload and expose body value."""
    from_payload = _tri_state_bool(payload.get(field))
    from_body = _parse_body_chain_bool(text, field)
    if from_payload is not None and from_body is not None and from_payload != from_body:
        return from_payload, "payload", from_body
    if from_payload is not None:
        return from_payload, "payload", None
    if from_body is not None:
        return from_body, "body", None
    return None, None, None


def _tri_state_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value) if value in (0, 1) else None
    s = str(value).strip().lower()
    if s in {"true", "yes", "1", "on"}:
        return True
    if s in {"false", "no", "0", "off"}:
        return False
    return None


def extract_related_project(*, body: str, title: str, payload: dict[str, Any], correlation_id: str | None) -> str | None:
    for key in ("related_project", "repo", "project", "project_id"):
        v = str(payload.get(key) or "").strip()
        if v and "/" in v:
            return v
    for match in FIELD_LINE.finditer(body or ""):
        if match.group(1).lower() in {"repo", "related_project", "project", "project_id"}:
            val = match.group(2).strip().strip("`")
            if val:
                return val
    m = GITHUB_REPO_RE.search(body or "") or GITHUB_REPO_RE.search(title or "")
    if m:
        return m.group(1)
    for m in GITHUB_REPO_INLINE.finditer(body or ""):
        return m.group(1)
    corr = (correlation_id or "").strip().lower()
    if corr.startswith("aws-iam-") or "aws-msp" in corr or "msp" in (body or "").lower()[:200]:
        return "Rafa-Innerchispa/inneros-autonomous-msp"
    return None


def _event_origin(body: str, title: str, payload: dict[str, Any]) -> str:
    text = f"{title}\n{body}".lower()
    if payload.get("informational_only") and "sqs" in text:
        if any(m in text for m in ("alarma sintética", "alarma sintetica", "synthetic", "lab2026")):
            return "aws_msp_lab_synthetic_alarm"
        return "aws_msp_lab_consume"
    if payload.get("handoff") or str(payload.get("phase") or ""):
        return "ops_completion_handoff"
    if "cloudtrail" in text and "pass" not in title.lower():
        return "cloudtrail_audit"
    return "agent_technical_status"


def build_technical_report(
    *,
    body: str,
    title: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
    from_agent: str | None = None,
) -> dict[str, Any]:
    """Structured view for ChatGPT readers; does not mutate stored body."""
    text = body or ""
    sqs_m = SQS_COUNTERS_RE.search(text)
    tok = TOKENS_RE.search(text)
    sqlite_m = SQLITE_INCIDENTS_RE.search(text)
    latency = _parse_latency_ms(text)

    def _int_or_none(val: Any) -> int | None:
        if val is None:
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    sqs = {
        "received": _int_or_none(payload.get("received")) if "received" in payload else (_int_or_none(sqs_m.group(1)) if sqs_m else None),
        "processed": _int_or_none(payload.get("ingested")) if "ingested" in payload else (_int_or_none(sqs_m.group(2)) if sqs_m else None),
        "deleted": _int_or_none(payload.get("deleted")) if "deleted" in payload else (_int_or_none(sqs_m.group(3)) if sqs_m else None),
        "duplicates": _int_or_none(payload.get("duplicates")) if "duplicates" in payload else (_int_or_none(sqs_m.group(4)) if sqs_m and sqs_m.lastindex and sqs_m.lastindex >= 4 else 0),
        "retry_pending": _int_or_none(payload.get("retry_pending")),
    }

    inference = {
        "model": payload.get("model") or (MODEL_RE.search(text).group(1) if MODEL_RE.search(text) else None),
        "request_id": payload.get("request_id") or (REQUEST_ID_RE.search(text).group(1) if REQUEST_ID_RE.search(text) else None),
        "latency_ms": payload.get("latency_ms") if payload.get("latency_ms") is not None else latency,
        "tokens_in": _int_or_none(payload.get("tokens_in")) if payload.get("tokens_in") is not None else (_int_or_none(tok.group(1)) if tok else None),
        "tokens_out": _int_or_none(payload.get("tokens_out")) if payload.get("tokens_out") is not None else (_int_or_none(tok.group(2)) if tok else None),
        "tokens_total": _int_or_none(payload.get("tokens_total")) if payload.get("tokens_total") is not None else (_int_or_none(tok.group(3)) if tok else None),
        "provider": payload.get("inference_provider") or ("local_http_200" if "local_http_200" in text else None),
    }

    journal_v, journal_src, journal_conflict = _resolve_chain_bool("journal_chain_valid", text=text, payload=payload)
    evidence_v, evidence_src, evidence_conflict = _resolve_chain_bool("evidence_chain_valid", text=text, payload=payload)
    sqlite: dict[str, Any] = {
        "incidents": _int_or_none(payload.get("sqlite_incidents")) if payload.get("sqlite_incidents") is not None else (_int_or_none(sqlite_m.group(1)) if sqlite_m else None),
        "revisions": _int_or_none(payload.get("sqlite_revisions")) if payload.get("sqlite_revisions") is not None else (_int_or_none(sqlite_m.group(2)) if sqlite_m else None),
        "journal_chain_valid": journal_v,
        "evidence_chain_valid": evidence_v,
        "ack_recorded": _tri_state_bool(payload.get("ack_recorded")),
    }
    chain_provenance = {
        k: v
        for k, v in (
            ("journal_chain_valid", journal_src),
            ("evidence_chain_valid", evidence_src),
        )
        if v
    }
    conflicts: dict[str, Any] = {}
    if journal_conflict is not None:
        conflicts["journal_chain_valid"] = {"payload": journal_v, "body": journal_conflict}
    if evidence_conflict is not None:
        conflicts["evidence_chain_valid"] = {"payload": evidence_v, "body": evidence_conflict}
    if chain_provenance:
        sqlite["field_provenance"] = chain_provenance
        sqlite["precedence"] = "payload_over_body_on_conflict"
    if conflicts:
        sqlite["conflicts"] = conflicts

    origin = _event_origin(text, title, payload)
    related = extract_related_project(body=text, title=title, payload=payload, correlation_id=correlation_id)

    exec_ids = list(
        dict.fromkeys(
            [str(payload.get("consume_execution_id") or ""), str(payload.get("evidence_execution_id") or "")]
            + EXEC_ID_RE.findall(text)
        )
    )
    exec_ids = [e for e in exec_ids if e]

    report: dict[str, Any] = {
        "schema_version": 1,
        "from_agent": (from_agent or payload.get("from_agent") or "").lower() or None,
        "related_project": related,
        "correlation_id": correlation_id,
        "event_origin": origin,
        "stage_status": payload.get("status") or ("PASS" if "PASS" in (title or "") else None),
        "sqs": sqs,
        "inference": inference,
        "sqlite": sqlite,
        "execution_ids": exec_ids,
        "ack": {"recorded": _tri_state_bool(payload.get("ack_recorded"))},
        "flags": {
            "informational_only": _tri_state_bool(payload.get("informational_only")),
            "do_not_auto_dispatch": _tri_state_bool(payload.get("do_not_auto_dispatch")),
            "no_new_ops_task": _tri_state_bool(payload.get("no_new_ops_task")),
            "trigger_repeated": _tri_state_bool(payload.get("trigger_repeated")),
            "stack_redeployed": _tri_state_bool(payload.get("stack_redeployed")),
        },
    }
    if origin == "aws_msp_lab_synthetic_alarm":
        report["provenance"] = {
            "summary_es": (
                "PASS de laboratorio sobre alarma sintética SQS (consume_once real); "
                "no es cierre de una OPS CloudTrail distinta."
            ),
            "do_not_link_cloudtrail_ops": True,
        }
    return report


def enrich_inbound_payload(
    *,
    body: str,
    title: str,
    payload: dict[str, Any] | None,
    correlation_id: str | None,
    from_agent: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Merge structured technical report into payload; return (payload, related_project)."""
    base = dict(payload or {})
    submitted = copy.deepcopy(base) if base else {}
    report = build_technical_report(
        body=body,
        title=title,
        payload=base,
        correlation_id=correlation_id,
        from_agent=from_agent,
    )
    related = extract_related_project(body=body, title=title, payload=base, correlation_id=correlation_id)
    merged = {**base, "technical_report": report}
    if related:
        merged.setdefault("related_project", related)
    if submitted and submitted != merged:
        merged.setdefault("payload_submitted", submitted)
    return merged, related


def materialize_for_reader(doc: dict[str, Any]) -> dict[str, Any]:
    """Read path: enrich legacy docs without rewriting Mongo (unless caller persists)."""
    if not doc:
        return doc
    out = dict(doc)
    payload = dict(out.get("payload") or {}) if isinstance(out.get("payload"), dict) else {}
    body = str(out.get("body") or out.get("content") or "")
    title = str(out.get("title") or out.get("subject") or "")
    corr = str(out.get("correlation_id") or "")
    from_agent = str(out.get("from_agent") or out.get("sender") or out.get("from") or "")
    if not out.get("related_project"):
        related = extract_related_project(body=body, title=title, payload=payload, correlation_id=corr)
        if related:
            out["related_project"] = related
    merged, related = enrich_inbound_payload(
        body=body, title=title, payload=payload, correlation_id=corr, from_agent=from_agent
    )
    payload = merged
    if related and not out.get("related_project"):
        out["related_project"] = related
    out["payload"] = payload
    out["technical_report"] = payload.get("technical_report")
    return out