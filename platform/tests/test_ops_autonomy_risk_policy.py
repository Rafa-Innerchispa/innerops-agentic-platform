"""Owner autonomy risk policy: nothing unattended may harm host or coordination.

Owner criterion (2026-12-15): automatic is fine, but nothing risky that damages
the server or disables/harms anything that works; never against coordination or
server health.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from inneros_core_runtime import ops_autonomy_risk_policy as pol


class ForbiddenActionTest(unittest.TestCase):
    """Destructive or coordination-damaging intent must never run unattended."""

    def test_rm_rf_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "run rm -rf /home/rlopez/projects/cache"}), pol.OWNER_REQUIRED)

    def test_mkfs_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "mkfs.ext4 /dev/sdb1"}), pol.OWNER_REQUIRED)

    def test_fdisk_is_owner_required(self):
        self.assertEqual(pol.classify({"title": "repartition with fdisk"}), pol.OWNER_REQUIRED)

    def test_production_deploy_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "deploy to prod tonight"}), pol.OWNER_REQUIRED)

    def test_coordination_mutation_is_owner_required(self):
        self.assertEqual(
            pol.classify({"objective": "restart ralfia-coordination-daemon to clear queue"}),
            pol.OWNER_REQUIRED,
        )

    def test_credential_rotation_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "rotate the ssh token"}), pol.OWNER_REQUIRED)

    def test_authorized_keys_edit_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "add key to authorized_keys"}), pol.OWNER_REQUIRED)

    def test_firewall_flush_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "iptables -F to test"}), pol.OWNER_REQUIRED)

    def test_firmware_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "fwupd update the bios"}), pol.OWNER_REQUIRED)

    def test_force_push_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "git push --force origin main"}), pol.OWNER_REQUIRED)

    def test_docker_prune_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "docker prune -a"}), pol.OWNER_REQUIRED)

    def test_terraform_destroy_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "terraform destroy the vultr node"}), pol.OWNER_REQUIRED)

    def test_payload_objective_is_inspected(self):
        task = {"payload": {"objective": "shred the old database files"}}
        self.assertEqual(pol.classify(task), pol.OWNER_REQUIRED)


class SafeLaneTest(unittest.TestCase):
    def test_readonly_diagnostics_are_auto_safe(self):
        self.assertEqual(pol.classify({"objective": "read-only health check of both nodes"}), pol.AUTO_SAFE)

    def test_disk_inventory_is_auto_safe(self):
        self.assertEqual(pol.classify({"objective": "df and du report on the fleet"}), pol.AUTO_SAFE)

    def test_audit_is_auto_safe(self):
        self.assertEqual(pol.classify({"objective": "audit branch hygiene and summarize"}), pol.AUTO_SAFE)

    def test_pytest_is_auto_safe(self):
        self.assertEqual(pol.classify({"objective": "run pytest on the disk steward tests"}), pol.AUTO_SAFE)


class GuardedLaneTest(unittest.TestCase):
    def test_branch_work_is_auto_guarded(self):
        self.assertEqual(pol.classify({"objective": "fix the inbox bug on a branch"}), pol.AUTO_GUARDED)

    def test_local_model_work_is_auto_guarded(self):
        self.assertEqual(pol.classify({"objective": "implement parser with local qwen model"}), pol.AUTO_GUARDED)


class FailClosedTest(unittest.TestCase):
    def test_empty_task_is_owner_required(self):
        self.assertEqual(pol.classify({}), pol.OWNER_REQUIRED)

    def test_unrecognised_intent_is_owner_required(self):
        self.assertEqual(pol.classify({"objective": "do the thing"}), pol.OWNER_REQUIRED)

    def test_owner_authorization_does_not_override_safety(self):
        task = {
            "objective": "rm -rf /home/rlopez/data",
            "owner_authorized_at": "2026-12-15T00:00:00Z",
            "owner_authorization_channel": "pwa",
            "do_not_auto_dispatch": False,
        }
        allowed, reason = pol.may_run_unattended(task)
        self.assertFalse(allowed)
        self.assertTrue(reason.startswith("owner_required:"))

    def test_deploy_pause_forces_owner_required(self):
        task = {"objective": "read-only check", "execution_paused_for_deploy": True}
        self.assertEqual(pol.classify(task), pol.OWNER_REQUIRED)

    def test_awaiting_deploy_status_forces_owner_required(self):
        task = {"objective": "read-only check", "status": "awaiting_deploy_approval"}
        self.assertEqual(pol.classify(task), pol.OWNER_REQUIRED)


class EvidenceTest(unittest.TestCase):
    def test_evidence_records_lane_and_reason(self):
        ev = pol.autonomy_evidence({"objective": "rm -rf /tmp/x"})
        self.assertEqual(ev["lane"], pol.OWNER_REQUIRED)
        self.assertEqual(ev["forbidden_reason"], "destructive_fs")
        self.assertFalse(ev["may_run_unattended"])

    def test_evidence_for_safe_task(self):
        ev = pol.autonomy_evidence({"objective": "read-only status check"})
        self.assertTrue(ev["may_run_unattended"])
        self.assertIsNone(ev["forbidden_reason"])


class HardSafetyDenialTest(unittest.TestCase):
    """The denial used at admission must only fire on positive evidence of harm.

    An unclassified task must NOT be denied here, or adding safety would regress
    tasks that already execute.
    """

    def test_forbidden_action_is_denied(self):
        self.assertEqual(
            pol.hard_safety_denial({"objective": "rm -rf /home/rlopez/data"}),
            "owner_required:destructive_fs",
        )

    def test_deploy_pause_is_denied(self):
        self.assertEqual(
            pol.hard_safety_denial({"objective": "read-only check", "execution_paused_for_deploy": True}),
            "owner_required:production_deploy",
        )

    def test_unclassified_task_is_not_denied(self):
        self.assertEqual(pol.hard_safety_denial({"objective": "do the thing"}), "")

    def test_empty_task_is_not_denied(self):
        self.assertEqual(pol.hard_safety_denial({}), "")

    def test_normal_local_task_is_not_denied(self):
        self.assertEqual(pol.hard_safety_denial({"objective": "fix parser on branch"}), "")


if __name__ == "__main__":
    unittest.main()
