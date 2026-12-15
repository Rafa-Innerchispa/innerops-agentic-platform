"""AG-37 must see peer-node disks, not only the host it runs on.

Regression: the steward ran on Intel, where /home/rlopez/projects resolves to
Intel's own root. AMD's real disk hit 100% (0 bytes free) and alerts stayed
empty because no node ever scanned the peer filesystem.
"""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from inneros_core_runtime import disk_steward as ds


class CrossNodeDiskTest(unittest.TestCase):
    def test_peer_targets_parses_label_host(self):
        with patch.dict(os.environ, {"DISK_PEER_HOSTS": "amd=192.168.1.5,intel=192.168.1.4"}):
            targets = ds._peer_targets()
        self.assertIn(("amd", "192.168.1.5"), targets)
        self.assertIn(("intel", "192.168.1.4"), targets)

    def test_peer_targets_empty_by_default(self):
        with patch.dict(os.environ, {"DISK_PEER_HOSTS": ""}, clear=False):
            self.assertEqual(ds._peer_targets(), [])

    def test_scan_peer_mounts_reports_unreachable_without_raising(self):
        with patch.object(ds.subprocess, "check_output", side_effect=OSError("no route")):
            out = ds.scan_peer_mounts("10.255.255.1", "ghost")
        self.assertFalse(out["reachable"])
        self.assertEqual(out["mounts"], [])
        self.assertIn("error", out)

    def test_cross_node_reports_critical_peer_mount(self):
        fake_df = (
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/nvme0n1p3 466000000000 466000000000 0 100% /home/rlopez/projects\n"
        )
        with patch.dict(os.environ, {"DISK_PEER_HOSTS": "amd=192.168.1.5"}, clear=False):
            with patch.object(ds.subprocess, "check_output", return_value=fake_df):
                rep = ds.cross_node_disk_report()
        self.assertEqual(len(rep["problems"]), 1)
        problem = rep["problems"][0]
        self.assertEqual(problem["mount"], "/home/rlopez/projects")
        self.assertEqual(problem["level"], "critical")
        self.assertEqual(problem["node"], "amd")


if __name__ == "__main__":
    unittest.main()
