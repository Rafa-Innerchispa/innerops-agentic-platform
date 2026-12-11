"""SMTP2GO HTTP API — transactional mail for Commerce outbox."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


_ENTITY_DEFAULT_SENDERS: dict[str, tuple[str, str]] = {
    "ent_innerchispa": ("SMTP2GO_SENDER_INNERCHISPA", "commerce@innerchispa.us"),
    "ent_pcdoctor": ("SMTP2GO_SENDER_PCDOCTOR", "commerce@pcdoctor.com.ec"),
    "pcdoctor_ai": ("SMTP2GO_SENDER_PCDOCTOR_AI", "commerce@pcdoctor.ai"),
    "creatorcore": ("SMTP2GO_SENDER_CREATORCORE", "commerce@creatorcore.ai"),
}


def sender_for_entity(seller_entity: str | None = None) -> str:
    if seller_entity:
        key = str(seller_entity).strip().lower()
        if key in _ENTITY_DEFAULT_SENDERS:
            env_name, default_addr = _ENTITY_DEFAULT_SENDERS[key]
            val = os.environ.get(env_name, "").strip()
            if val:
                return val
            return default_addr
    return os.environ.get("SMTP2GO_SENDER", "commerce@innerchispa.us").strip()


def smtp2go_configured() -> bool:
    return bool(os.environ.get("SMTP2GO_API_KEY", "").strip())


def send_transactional_email(
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    sender: str | None = None,
    seller_entity: str | None = None,
    custom_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    api_key = os.environ.get("SMTP2GO_API_KEY", "").strip()
    resolved_sender = (sender or "").strip() or sender_for_entity(seller_entity)
    if not api_key:
        return {"ok": False, "error": "smtp2go_not_configured"}
    payload: dict[str, Any] = {
        "api_key": api_key,
        "to": [to_email],
        "sender": resolved_sender,
        "subject": subject,
        "text_body": text_body,
    }
    if html_body:
        payload["html_body"] = html_body
    if custom_headers:
        payload["custom_headers"] = [{"header": k, "value": v} for k, v in custom_headers.items()]
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        "https://api.smtp2go.com/v3/email/send",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        return {"ok": False, "error": "smtp2go_http_error", "status": exc.code, "detail": detail}
    except urllib.error.URLError as exc:
        return {"ok": False, "error": "smtp2go_network", "detail": str(exc.reason)}
    if body.get("data", {}).get("succeeded", 0) < 1:
        return {"ok": False, "error": "smtp2go_rejected", "response": body}
    eid = body.get("data", {}).get("email_id")
    mid: str | None = None
    if isinstance(eid, str) and eid.strip():
        mid = eid.strip()
    elif isinstance(eid, list) and eid:
        mid = str(eid[0])
    return {"ok": True, "sender": resolved_sender, "provider_message_id": mid or body.get("request_id"), "raw": body}