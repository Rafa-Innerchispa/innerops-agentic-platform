"""AG-37 must see peer-node disks, not only the host it runs on.

Regression: the steward ran on Intel, where /home/rlopez/projects resolves to
Intel's own root. AMD's real disk hit 100% (0 bytes free) and alerts stayed
empty because no node ever scanned the peer filesystem.

The peer SSH identity is a forced command with an allowlist, so the scan must go
through the helper's read-only `disk_mounts` action rather than raw `df`.
"""

import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from inneros_core_runtime import disk_steward as ds


def _helper_payload(df_text: str) -> str:
    return json.dumps({"ok": True, "hostname": {"ok": True, "stdout": "amd\n"}, "df": {"ok": True, "stdout": df_text}})


class CrossNodeDiskTest(unittest.TestCase):
    def test_peer_targets_parses_label_host(self):
        with patch.dict(os.environ, {"DISK_PEER_HOSTS": "amd=192.168.1.5,intel=192.168.1.4"}):
            targets = ds._peer_targets()
        self.assertIn(("amd", "192.168.1.5"), targets)
        self.assertIn(("intel", "192.168.1.4"), targets)

    def test_peer_targets_empty_by_default(self):
        with patch.dict(os.environ, {"DISK_PEER_HOSTS": ""}, clear=False):
            self.assertEqual(ds._peer_targets(), [])

    def test_scan_reports_unreachable_without_raising(self):
        with patch.object(ds.subprocess, "check_output", side_effect=OSError("no route")):
            out = ds.scan_peer_mounts("10.255.255.1", "ghost")
        self.assertFalse(out["reachable"])
        self.assertEqual(out["mounts"], [])
        self.assertIn("error", out)

    def test_scan_rejects_denied_forced_command(self):
        """A forced-command denial is non-JSON output, not a crash."""
        with patch.object(ds.subprocess, "check_output", return_value="peer_ops_command_denied\n"):
            out = ds.scan_peer_mounts("192.168.1.5", "amd")
        self.assertFalse(out["reachable"])
        self.assertIn("bad_helper_json", out["error"])

    def test_scan_parses_separate_mounts_not_just_root(self):
        df_text = (
            "Filesystem                             1-blocks         Used     Available Capacity Mounted on\n"
            "tmpfs                                6472830976      3088384    6469742592       1% /run\n"
            "/dev/mapper/ubuntu--vg-ubuntu--lv  500235124736 277969657856  200800591872      59% /\n"
            "/dev/nvme0n1p3                     499695837184  12591177728  461646233600       3% /home/rlopez/projects\n"
            "/dev/sdb1                         1967844950016 563405758464 1304402579456      31% /home/rlopez/data\n"
        )
        with patch.object(ds.subprocess, "check_output", return_value=_helper_payload(df_text)):
            out = ds.scan_peer_mounts("192.168.1.5", "amd")
        self.assertTrue(out["reachable"])
        mounts = {m["mount"] for m in out["mounts"]}
        self.assertIn("/home/rlopez/projects", mounts)
        self.assertIn("/home/rlopez/data", mounts)
        # tmpfs must be filtered out
        self.assertNotIn("/run", mounts)

    def test_cross_node_reports_critical_peer_mount(self):
        df_text = (
            "Filesystem 1-blocks Used Available Capacity Mounted on\n"
            "/dev/nvme0n1p3 466000000000 466000000000 0 100% /home/rlopez/projects\n"
        )
        with patch.dict(os.environ, {"DISK_PEER_HOSTS": "amd=192.168.1.5"}, clear=False):
            with patch.object(ds.subprocess, "check_output", return_value=_helper_payload(df_text)):
                rep = ds.cross_node_disk_report()
        self.assertEqual(len(rep["problems"]), 1)
        problem = rep["problems"][0]
        self.assertEqual(problem["mount"], "/home/rlopez/projects")
        self.assertEqual(problem["level"], "critical")
        self.assertEqual(problem["node"], "amd")


if __name__ == "__main__":
    unittest.main()
