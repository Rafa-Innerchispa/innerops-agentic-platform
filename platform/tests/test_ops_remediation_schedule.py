"""Schedule layer — no Mongo required when events disabled."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from inneros_core_runtime.ops_remediation_schedule import schedule_ops_remediation


class OpsRemediationScheduleTests(unittest.TestCase):
    def test_disabled_is_noop(self) -> None:
        with patch.dict(os.environ, {"INNEROS_REMEDIATION_EVENTS": "0"}):
            out = schedule_ops_remediation("ops_x", "gate_denied")
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("skipped"), "remediation_events_disabled")


if __name__ == "__main__":
    unittest.main()