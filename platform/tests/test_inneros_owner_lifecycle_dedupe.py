from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime.notifications import inneros_owner_lifecycle as life


@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle.ntfy.configured", return_value=True)
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle.LIFECYCLE_ON", return_value=True)
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle._dedupe_seen", return_value=False)
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle._dedupe_mark_sent")
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle.ntfy.publish")
def test_lifecycle_dedupe_after_publish_ok(mock_publish, mock_mark, *_flags):
    mock_publish.return_value = {"ok": True, "id": "abc123"}
    out = life.notify_lifecycle({"task_id": "ops_deadbeef", "title": "x"}, event="failed")
    assert out.get("ok") is True
    mock_mark.assert_called_once()
    assert mock_mark.call_args.kwargs.get("publish_ok") is True


@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle.ntfy.configured", return_value=True)
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle.LIFECYCLE_ON", return_value=True)
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle._dedupe_seen", return_value=False)
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle._dedupe_mark_sent")
@mock.patch("inneros_core_runtime.notifications.inneros_owner_lifecycle.ntfy.publish")
def test_lifecycle_no_dedupe_when_publish_fails(mock_publish, mock_mark, *_flags):
    mock_publish.return_value = {"ok": False, "error": "timeout"}
    life.notify_lifecycle({"task_id": "ops_deadbeef", "title": "x"}, event="failed")
    mock_mark.assert_not_called()