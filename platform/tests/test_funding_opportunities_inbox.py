"""Unified funding opportunity inbox."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from inneros_core_runtime import funding_opportunities_inbox as foi


class FundingOpportunitiesInboxTests(unittest.TestCase):
    def test_local_tier_hint_coding_vs_ide(self) -> None:
        self.assertEqual(foi._local_tier_hint("Small CLI script for hackathon"), "C_qwen_local")
        self.assertEqual(foi._local_tier_hint("Build SDK integration for hardware"), "B_ide_session")

    def test_oid_key_stable(self) -> None:
        a = foi._oid_key("email", "msg_abc")
        b = foi._oid_key("email", "msg_abc")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("opp_"))


if __name__ == "__main__":
    unittest.main()