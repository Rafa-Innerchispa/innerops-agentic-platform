"""Normalize important agent messages into durable, linked ops tasks."""

from __future__ import annotations

import re
from typing import Any

from raphiia_openai import agent_identity, coordination_live, mongo_store, ralfia_time
from raphiia_openai.settings import COL_AGENT_MESSAGES
from . import agent_autonomy_policy


_TASK_TITLE = re.compile(r"^\s*\[(?:OPS|P[0-3]|E2E\s+P[0-3])(?:\s+[^]]*)?\]", re.IGNORECASE)
_TASK_BODY = re.compile(r"\b(?:INSTRUCCI[ÓO]N|TAREA|ORDEN)\s+P[0-3]\b", re.IGNORECASE)
_OWNER_EXECUTION_MARKERS = (
    "orden unica",
    "correccion:",
    "corrección:",
    "entregable ",
    "habilitar ",
    "mcp_capability",
    "implementacion:",
    "implementación:",
    "restaurar capacidad",
    "regresión mcp",
    "regresion mcp",
    "reintento ",
    "no ejecutarlo antigravity",
    "capability_implementation",
)
_ADVISORY = re.compile(
    r"\b(?:recomendaci[oó]n(?:es)?|observaci[oó]n(?:es)?|feedback|valoraci[oó]n|sugerencias?|"
    r"recomiendo|sugiero|hallazgos?|auditor[ií]a|no autorizo|sin autorizaci[oó]n)\b",
    re.IGNORECASE,
)
# Message types that report state. They are never orders, so they must not
# silently become one; explicit opt-in is required.
_NON_ORDER_MESSAGE_TYPES = frozenset({"status", "event", "reply", "handoff"})

_FIELD = re.compile(
    r"^\s*(correlation_id|project|project_id|repo|related_project|conversation_ref)\s*:\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _body_fields(body: str) -> dict[str, str]:
    return {match.group(1).lower(): match.group(2).strip() for match in _FIELD.finditer(body or "")}


def _list_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _checklist_from_body(body: str) -> list[str]:
    items: list[str] = []
    for line in (body or "").splitlines():
        match = re.match(r"^\s*-\s*(?:\[[ xX]\]\s*)?(.+?)\s*$", line)
        if match:
            item = match.group(1).strip()
            if item and not _FIELD.match(item):
                items.append(item)
    if items:
        return items
    meaningful = [
        line.strip()
        for line in (body or "").splitlines()
        if line.strip() and not _FIELD.match(line)
    ]
    return [" ".join(meaningful)[:2000]] if meaningful else []


def _looks_like_owner_execution_order(
    *,
    title: str,
    body: str,
    priority: str,
    payload: dict[str, Any],
) -> bool:
    text = f"{title or ''}\n{body or ''}".lower()
    if payload.get("request_type") or payload.get("required_ids") or payload.get("mcp_capabilities"):
        return True
    if any(marker in text for marker in _OWNER_EXECUTION_MARKERS):
        return True
    pri = str(priority or "").strip().lower()
    if pri in {"p0", "p1", "high", "critical"} and len((body or "").strip()) >= 400:
        if any(w in text for w in ("antigravity", "implement", "entreg", "restaur", "mcp ", "worktree", "repo ")):
            return True
    return False


def should_create_task(
    *,
    title: str,
    body: str,
    message_type: str,
    payload: dict[str, Any] | None,
    priority: str = "normal",
) -> bool:
    payload = payload or {}
    if payload.get("requirements_amendment") is True or payload.get("amends_task_id"):
        return False
    if payload.get("coordination_only") is True or payload.get("no_ops_task") is True:
        return False
    if payload.get("advisory_only") is True:
        return False

    # An observation is not an order. Only an explicit opt-in may turn advisory
    # prose into executable work; otherwise a word like "habilitar" inside a
    # recommendation would silently authorise execution on the owner's behalf.
    explicit = payload.get("auto_create_ops_task") is True
    if not explicit:
        if str(message_type or "").strip().lower() in _NON_ORDER_MESSAGE_TYPES:
            return False
        if _ADVISORY.search(f"{title or ''}\n{body or ''}"):
            return False
    return bool(
        str(message_type or "").strip().lower() == "task"
        or payload.get("auto_create_ops_task") is True
        or _TASK_TITLE.search(title or "")
        or _TASK_BODY.search(body or "")
        or _looks_like_owner_execution_order(title=title, body=body, priority=priority, payload=payload)
    )


def _is_requirements_amendment(
    *,
    title: str,
    body: str,
    message_type: str,
    payload: dict[str, Any] | None,
    reply_to: str | None,
) -> bool:
    payload = payload or {}
    if payload.get("requirements_amendment") is True or payload.get("amends_task_id"):
        return True
    if payload.get("task_id") and str(message_type or "").lower() in {"amendment", "requirements", "reply"}:
        return True
    if reply_to and not should_create_task(title=title, body=body, message_type=message_type, payload=payload):
        return True
    return False


def ingest_agent_message(
    *,
    from_agent: str,
    target_agent: str,
    title: str,
    body: str,
    priority: str = "normal",
    correlation_id: str | None = None,
    message_type: str = "message",
    payload: dict[str, Any] | None = None,
    reply_to: str | None = None,
    idempotency_key: str | None = None,
    related_project: str | None = None,
) -> dict[str, Any]:
    """Persist a message and, when explicitly task-like, create a linked ops task."""
    from raphiia_openai.memory import agent_messages

    payload_raw = dict(payload or {})
    from_identity = agent_identity.identity_from_payload(from_agent, payload_raw)
    target_identity = agent_identity.identity_from_payload(target_agent, payload_raw)
    task_like = should_create_task(
        title=title,
        body=body,
        message_type=message_type,
        payload=payload_raw,
        priority=priority,
    )
    payload_n = (
        agent_autonomy_policy.enrich_payload(payload_raw, target=target_identity["mailbox"])
        if task_like
        else payload_raw
    )
    body_n = (
        agent_autonomy_policy.enrich_body(body, target=target_identity["mailbox"], payload=payload_n)
        if task_like
        else body
    )
    fields = _body_fields(body_n)
    correlation = (correlation_id or fields.get("correlation_id") or "").strip() or None
    project = (
        str(related_project or "").strip()
        or str(
            payload_n.get("related_project")
            or payload_n.get("repo")
            or payload_n.get("project")
            or payload_n.get("project_id")
            or fields.get("related_project")
            or fields.get("repo")
            or fields.get("project")
            or fields.get("project_id")
            or ""
        ).strip()
        or None
    )
    conversation_ref = str(payload_n.get("conversation_ref") or fields.get("conversation_ref") or "").strip() or None
    from inneros_core_runtime import technical_report_envelope as tre

    payload_n, project_from_report = tre.enrich_inbound_payload(
        body=body_n,
        title=title,
        payload=payload_n,
        correlation_id=correlation,
        from_agent=from_identity["mailbox"],
    )
    if not project and project_from_report:
        project = project_from_report
    message = agent_messages.create_agent_message(
        from_agent=from_identity["mailbox"],
        target_agent=target_identity["mailbox"],
        title=title,
        body=body_n,
        priority=priority,
        correlation_id=correlation,
        message_type=message_type,
        payload=payload_n,
        reply_to=reply_to,
        idempotency_key=idempotency_key,
        related_project=project,
    )
    if message.get("ok") and _is_requirements_amendment(
        title=title,
        body=body_n,
        message_type=message_type,
        payload=payload_n,
        reply_to=reply_to,
    ):
        from inneros_core_runtime import ops_task_requirements as otr

        amendment = otr.ingest_message_as_amendment(
            {
                **message,
                "reply_to": reply_to,
                "payload": payload_n,
                "body": body_n,
            }
        )
        return {
            **message,
            "requirements_amendment": amendment,
            "task_work_done": False,
            "requirements_applied": amendment.get("lifecycle") in {"applied", "verified"},
        }
    if not message.get("ok") or not should_create_task(
        title=title,
        body=body_n,
        message_type=message_type,
        payload=payload_n,
        priority=priority,
    ):
        if message.get("ok") and _looks_like_owner_execution_order(
            title=title, body=body_n, priority=priority, payload=payload_n
        ):
            message["ops_task_required"] = True
            message["ops_task_hint"] = (
                "Este mensaje es una orden ejecutable pero no generó OPS. "
                "Vuelve a enviar con message_type=task o invoca create_ops_task directamente."
            )
        return message

    message_id = str(message.get("message_id") or "")
    correlation = str(message.get("correlation_id") or correlation or message_id)
    task = coordination_live.create_ops_task(
        assignee=target_identity["mailbox"],
        title=re.sub(r"^\s*\[[^]]+\]\s*", "", title).strip() or title.strip(),
        checklist=_list_value(payload_n.get("checklist")) or _checklist_from_body(body),
        evidence_required=_list_value(payload_n.get("evidence_required")),
        priority=priority,
        from_agent=from_identity["actor_id"],
        correlation_id=correlation,
        source_message_id=message_id,
        conversation_ref=conversation_ref,
        related_project=project,
        project_id=str(payload_n.get("project_id") or "").strip() or None,
        repo=str(payload_n.get("repo") or fields.get("repo") or "").strip() or None,
        base_ref=str(payload_n.get("base_ref") or "").strip() or None,
        work_branch=str(payload_n.get("work_branch") or "").strip() or None,
        task_class=str(payload_n.get("task_class") or "").strip() or None,
        execution_lane=str(payload_n.get("execution_lane") or "").strip() or None,
        provider_transport=str(payload_n.get("provider_transport") or "").strip() or None,
        runtime_profile=str(payload_n.get("runtime_profile") or "").strip() or None,
        execution_policy=agent_autonomy_policy.default_execution_policy(
            payload_n.get("execution_policy"),
            target=target_identity["mailbox"],
            payload=payload_n,
        ),
        preferred_provider=str(payload_n.get("preferred_provider") or "").strip() or None,
        preferred_model=payload_n.get("preferred_model")
        if "preferred_model" in payload_n
        else (str(payload_n.get("preferred_model") or "").strip() or None),
        idempotency_key=str(payload_n.get("idempotency_key") or idempotency_key or "").strip() or None,
        objective=str(body_n or "")[:8000] or None,
        dispatch_mode=str(payload_n.get("dispatch_mode") or "").strip() or None,
        do_not_auto_dispatch=bool(payload_n.get("do_not_auto_dispatch"))
        if payload_n.get("do_not_auto_dispatch") is not None
        else None,
        model_preflight_required=bool(payload_n.get("model_preflight_required"))
        if payload_n.get("model_preflight_required") is not None
        else None,
        payload=payload_n,
    )
    if task.get("ok"):
        now = ralfia_time.now_utc_iso()
        task_id = task.get("task_id")
        mongo_store.get_db()[COL_AGENT_MESSAGES].update_one(
            {"message_id": message_id},
            {
                "$set": {
                    "type": "task",
                    "task_id": task_id,
                    "correlation_id": correlation,
                    "related_project": project,
                    "conversation_ref": conversation_ref,
                    "from_identity": from_identity,
                    "target_identity": target_identity,
                    "actor_instance": from_identity["actor_id"],
                    "target_instance": target_identity["actor_id"],
                    "normalized_at": now,
                    "updated_at": now,
                },
                "$addToSet": {"tags": {"$each": ["ops_task", str(task_id), correlation]}},
            },
        )
        task["source_message_id"] = message_id
        try:
            from inneros_core_runtime import human_task_id as hti

            bundle = hti.owner_reference_bundle({**task, "source_message_id": message_id})
            task["owner_pocket_line"] = bundle.get("pocket_line")
            task["owner_say_to_user_es"] = bundle.get("owner_say_to_user_es")
        except Exception:
            pass
    out = {**message, "normalization": task}
    if task.get("ok") and task.get("task_id"):
        out["task_id"] = task["task_id"]
        out["owner_pocket_line"] = task.get("owner_pocket_line")
        out["owner_say_to_user_es"] = task.get("owner_say_to_user_es")
        out["orden_enviada"] = (
            f"Orden registrada: {task.get('owner_pocket_line') or task.get('task_id')}. "
            "Autoriza en InnerOS Push cuando llegue la notificación."
        )
    elif task.get("ok") is False:
        out["ops_task_required"] = True
        out["orden_enviada"] = ""
    return out
