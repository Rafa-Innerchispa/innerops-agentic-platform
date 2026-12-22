"""Email routing → owner ntfy for noteworthy mail."""

from __future__ import annotations

from unittest.mock import patch

from inneros_core_runtime.notifications.email_router import notify_email_owner_ntfy


def test_hackathon_triggers_ntfy():
    with patch("inneros_core_runtime.notifications.inneros_ntfy_client.publish") as pub:
        pub.return_value = {"ok": True, "id": "x"}
        out = notify_email_owner_ntfy(
            {"subject": "Devpost Hackathon", "from_addr": "a@b.com", "mail_id": "m1"},
            {"priority": "low"},
            {"module": "hackathons", "agent_id": "AG-53", "next_step": "Review"},
        )
    assert out.get("ok") is True
    pub.assert_called_once()


def test_low_priority_marketing_skips():
    out = notify_email_owner_ntfy(
        {"subject": "Newsletter", "from_addr": "a@b.com"},
        {"priority": "low", "category": "marketing"},
        {"module": "ads", "priority": "low"},
    )
    assert out.get("skipped") == "not_noteworthy"