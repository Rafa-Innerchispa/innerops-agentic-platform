from unittest import mock

from inneros_core_runtime.notifications import ops_task_alerts as alerts


def test_resend_bypasses_duplicate_and_in_progress(monkeypatch):
    monkeypatch.setenv("INNEROS_WHATSAPP_NOTIFICATIONS", "1")
    monkeypatch.setenv("NOTIFY_OPS_TASKS", "1")
    monkeypatch.setenv("NOTIFY_CURSOR_AWAITING_CLAIM", "1")
    task = {
        "task_id": "ops_82694c0a178a",
        "title": "Muse auth",
        "status": "in_progress",
        "assignee": "meta",
        "preferred_provider": "muse",
        "owner_approval_required": True,
        "correlation_id": "muse-auth",
    }
    alerts._STATE["cooldowns"] = {"cursor_claim:dead": 1.0}
    alerts._STATE["sent"] = ["ops_82694c0a178a"]
    fake_db = mock.MagicMock()
    with mock.patch.object(alerts, "owner_claim_duplicate_suppressed", return_value=True), mock.patch.object(
        alerts, "send_alert_whatsapp", return_value={"ok": True}
    ) as send, mock.patch(
        "inneros_core_runtime.execution_binding.requires_external_owner_authorization",
        return_value=True,
    ), mock.patch(
        "inneros_core_runtime.execution_binding.resolve_execution_binding",
        return_value={"lane": "interactive"},
    ), mock.patch(
        "raphiia_openai.mongo_store.get_db",
        return_value={"ralfia_ops_tasks": fake_db},
    ):
        out = alerts.resend_awaiting_claim_notification(task)
    assert out["ok"] is True
    send.assert_called_once()
    body = send.call_args[0][0]
    assert "Meta/Muse" in body or "Muse" in body
