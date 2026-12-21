from __future__ import annotations

from unittest.mock import MagicMock

import inneros_core_runtime.notifications.inneros_owner_lifecycle as lifecycle


def test_ntfy_publish_returns_message_id(monkeypatch) -> None:
    monkeypatch.setenv("INNEROS_NTFY_URL", "http://127.0.0.1:2586")
    monkeypatch.setenv("INNEROS_NTFY_TOPIC", "ralfia-owner-ops-test")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": "abc123", "time": 1}

    mock_post = MagicMock(return_value=mock_resp)
    monkeypatch.setattr(
        "inneros_core_runtime.notifications.inneros_ntfy_client.httpx.post",
        mock_post,
    )

    from inneros_core_runtime.notifications import inneros_ntfy_client as ntfy

    out = ntfy.publish("hola", title="t")
    assert out.get("ok") is True
    assert out.get("id") == "abc123"


def test_email_lifecycle_muted_by_default(monkeypatch) -> None:
    monkeypatch.delenv("NOTIFY_OPS_LIFECYCLE_EMAIL", raising=False)
    task = {"title": "[Correo/AG-17] foo", "task_id": "ops_x", "correlation_id": "email:1"}
    assert lifecycle._email_lifecycle_noise(task) is True


def test_email_lifecycle_allowed_when_env_on(monkeypatch) -> None:
    monkeypatch.setenv("NOTIFY_OPS_LIFECYCLE_EMAIL", "1")
    task = {"title": "[Correo/AG-17] foo", "task_id": "ops_x"}
    assert lifecycle._email_lifecycle_noise(task) is False