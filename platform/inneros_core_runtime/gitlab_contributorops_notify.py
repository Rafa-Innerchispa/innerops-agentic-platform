"""Entrega owner agente forja dual (GitHub + GitLab): ntfy primero, luego WA/correo."""

from __future__ import annotations

import os
from typing import Any

OWNER_EMAIL = os.environ.get("RALFIA_OWNER_ALERT_EMAIL", "rafagye@gmail.com").strip()


def _ntfy_enabled() -> bool:
    for key in ("REPO_FORGE_AGENT_NTFY", "GITLAB_CONTRIBUTOROPS_NTFY"):
        v = os.environ.get(key, "1").strip().lower()
        if v in {"0", "false", "no", "off"}:
            return False
    return True


def deliver_owner_ntfy(message: str, *, severity: str = "S2", dedupe_key: str | None = None) -> dict[str, Any]:
    """Mismo canal que OPS GitHub (ntfy → PWA/Alexa lifecycle opcional)."""
    text = (message or "").strip()
    if not text or not _ntfy_enabled():
        return {"ok": False, "skipped": "ntfy_off_or_empty"}
    try:
        from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy

        if not ntfy.configured():
            return {"ok": False, "skipped": "ntfy_not_configured"}
        prio = "max" if severity.upper() in {"S0", "S1", "AUTH"} else "high" if severity.upper() == "S2" else "default"
        title = f"GitHub+GitLab · {severity}"
        out = ntfy.publish(
            text[:3800],
            title=title,
            tags=["github", "gitlab", "gear"],
            priority=prio,
            click=os.environ.get("REPO_FORGE_NTFY_CLICK", os.environ.get("GITLAB_CONTRIBUTOROPS_NTFY_CLICK", "https://gitlab.com/rafagye")),
            extras={"channel": "repo_forge_agent", "dedupe_key": dedupe_key or ""},
        )
        return out
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def deliver_owner_message(message: str, *, severity: str = "S2", dedupe_key: str | None = None) -> dict[str, Any]:
    """Intenta WhatsApp (primary→amd); si falla, correo SMTP vía email_accounts."""
    text = (message or "").strip()
    if not text:
        return {"ok": False, "error": "empty_message"}

    channels: dict[str, Any] = {}
    ntfy_out = deliver_owner_ntfy(text, severity=severity, dedupe_key=dedupe_key)
    channels["inneros_ntfy"] = ntfy_out
    if ntfy_out.get("ok"):
        return {"ok": True, "channel": "inneros_ntfy", "ntfy": ntfy_out}
    try:
        from raphiia_openai.notifications.evolution_client import send_alert_whatsapp

        wa = send_alert_whatsapp(text, prefix_node=True)
        channels["whatsapp"] = wa
        if wa.get("ok"):
            return {"ok": True, "channel": "whatsapp", "whatsapp": wa}
    except Exception as exc:
        channels["whatsapp"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from raphiia_openai.notifications import email_client

        subject = f"[GitLab ContributorOps {severity}] {text[:90].replace(chr(10), ' ')}"
        mail = email_client.send_email(
            to_addr=OWNER_EMAIL,
            subject=subject,
            body=text,
            from_account="rlopez@pcdoctor.com.ec",
            idempotency_key=dedupe_key or f"contribops:{hash(text) & 0xFFFFFFFFFFFF}",
        )
        channels["email"] = mail
        if mail.get("ok"):
            return {"ok": True, "channel": "email", "email": mail, "whatsapp": channels.get("whatsapp")}
    except Exception as exc:
        channels["email"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from raphiia_openai import mongo_store

        mongo_store.log_coordination(
            agent="GITLAB_CONTRIBUTOROPS",
            summary=text[:500],
            event="owner_notify_fallback",
            project="gitlab-contributorops",
            metadata={"severity": severity, "channels": channels, "dedupe_key": dedupe_key},
        )
    except Exception:
        pass
    return {"ok": False, "error": "all_channels_failed", "channels": channels}
