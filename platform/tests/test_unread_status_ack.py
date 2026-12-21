"""Regression: 'unread' delivery messages must be visible and ackable.

durable_coordination_spine writes status="unread". Before this fix,
VISIBLE_INBOX_STATUSES excluded "unread" and ack_agent_message rejected it with
message_not_open, so 3,206 messages were permanently invisible to every inbox
poll and no agent could ever consume them.
"""

import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from inneros_core_runtime.memory import agent_messages as am


class UnreadStatusContractTest(unittest.TestCase):
    def test_unread_is_visible_in_inbox(self):
        self.assertIn(
            "unread",
            am.VISIBLE_INBOX_STATUSES,
            "unread messages must appear in inbox polls or they are lost forever",
        )

    def test_unread_is_ackable(self):
        self.assertIn("unread", am.ACKABLE_STATUSES)
        self.assertIn("open", am.ACKABLE_STATUSES)

    def test_ack_accepts_unread_message(self):
        fake_db = MagicMock()
        fake_db[am.COL_AGENT_MESSAGES].find_one.return_value = {
            "message_id": "msg_unread_1",
            "target_agent": "cursor",
            "status": "unread",
        }
        update_result = MagicMock()
        update_result.modified_count = 1
        fake_db[am.COL_AGENT_MESSAGES].update_one.return_value = update_result

        with patch.object(am.mongo_store, "get_db", return_value=fake_db):
            out = am.ack_agent_message("msg_unread_1", "cursor")

        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("status"), "acknowledged")

        # The update filter must accept unread, not only open.
        _args, kwargs = fake_db[am.COL_AGENT_MESSAGES].update_one.call_args
        flt = _args[0]
        self.assertIn("status", flt)
        status_filter = flt["status"]
        self.assertIsInstance(status_filter, dict)
        self.assertIn("unread", status_filter["$in"])

    def test_ack_still_rejects_terminal_message(self):
        fake_db = MagicMock()
        fake_db[am.COL_AGENT_MESSAGES].find_one.return_value = {
            "message_id": "msg_done_1",
            "target_agent": "cursor",
            "status": "done",
        }
        with patch.object(am.mongo_store, "get_db", return_value=fake_db):
            out = am.ack_agent_message("msg_done_1", "cursor")
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("error"), "message_not_open")


if __name__ == "__main__":
    unittest.main()
