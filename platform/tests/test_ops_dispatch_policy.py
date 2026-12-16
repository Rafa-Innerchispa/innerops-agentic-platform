"""Dispatch policy: local-first models, studio coding vs deploy handoff."""
from __future__ import annotations

import unittest

from inneros_core_runtime import execution_binding as eb
from inneros_core_runtime import ops_dispatch_policy as odp
from inneros_core_runtime import ops_studio_render_routing as osr


class OpsDispatchPolicyTests(unittest.TestCase):
    def test_local_first_skips_external_spend_auth(self) -> None:
        task = {
            "assignee": "antigravity",
            "execution_lane": "antigravity_interactive",
            "payload": {"allow_cloud_inference": False},
            "objective": "Usar solo infraestructura y modelos locales.",
        }
        self.assertTrue(odp.task_forbids_paid_cloud(task))
        self.assertFalse(eb.requires_external_owner_authorization(task))

    def test_studio_coding_not_render_preflight(self) -> None:
        task = {
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "objective": "Conectar Qwen MCP en AMD para ChatGPT Web Studio",
            "task_class": "coding",
        }
        self.assertTrue(odp.is_studio_product_coding_task(task))
        self.assertFalse(osr.is_studio_render_task(task))

    def test_host_deploy_handoff_skips_headless(self) -> None:
        task = {
            "title": "Publicar compilación Studio",
            "objective": "Promover en Intel 1.4 inneros-local-studio.service ya compilado",
            "payload": {"allow_cloud_inference": False, "scope": "deploy existing build"},
        }
        out = odp.apply_dispatch_policy(
            {"assignee": "antigravity", "execution_lane": "antigravity_interactive", **task}
        )
        self.assertTrue(odp.is_host_service_deploy_task(out))
        self.assertTrue(odp.requires_ide_handoff_not_headless(out))
        self.assertTrue(out.get("do_not_auto_dispatch"))
        self.assertEqual(out.get("preferred_model"), "local-first-handoff")

    def test_no_external_spend_flag(self) -> None:
        task = {"payload": {"no_external_spend": True}, "assignee": "antigravity", "task_class": "coding"}
        self.assertTrue(odp.task_forbids_paid_cloud(task))
        out = odp.apply_dispatch_policy(task)
        self.assertEqual(out.get("preferred_model"), "local-first-handoff")
        self.assertTrue((out.get("payload") or {}).get("skip_antigravity_subscription_bounded"))

    def test_cursor_studio_local_first_is_ide_handoff_not_headless(self) -> None:
        task = {
            "assignee": "cursor",
            "execution_lane": "cursor_interactive",
            "execution_policy": "local_first",
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "task_class": "development",
            "objective": "Qwen MCP integración sin créditos externos",
            "preferred_model": "composer-2.5-fast",
        }
        out = odp.apply_dispatch_policy(task)
        self.assertTrue(odp.requires_ide_handoff_not_headless(out))
        self.assertTrue(out.get("do_not_auto_dispatch"))
        self.assertEqual((out.get("payload") or {}).get("interaction_mode"), "ide_handoff")
        self.assertFalse(odp.studio_autonomous_after_owner_auth({**out, "owner_authorized_at": "2026-12-16T00:00:00Z"}))

    def test_local_first_blocks_paid_model_without_headless_opt_in(self) -> None:
        task = {
            "assignee": "cursor",
            "execution_policy": "local_first",
            "preferred_model": "composer-2.5-fast",
            "payload": {"no_external_spend": True},
        }
        blocks = odp.assignee_model_coherence_blockers(task)
        self.assertTrue(blocks)
        self.assertEqual(blocks[0]["code"], "local_first_conflicts_with_paid_model")

    def test_local_first_codex_same_coherence_rule(self) -> None:
        task = {
            "assignee": "codex",
            "execution_policy": "local_first",
            "preferred_model": "gpt-5.6-sol",
            "payload": {"no_external_spend": True},
        }
        blocks = odp.assignee_model_coherence_blockers(task)
        self.assertEqual(blocks[0]["code"], "local_first_conflicts_with_paid_model")

    def test_ide_headless_opt_in_any_agent(self) -> None:
        task = {
            "assignee": "antigravity",
            "execution_policy": "local_first",
            "preferred_model": "gemini-2.5-pro",
            "payload": {"antigravity_headless_automation": True},
        }
        self.assertTrue(odp.ide_headless_automation_requested(task, "antigravity"))
        self.assertEqual(odp.assignee_model_coherence_blockers(task), [])

    def test_assignee_panorama_assignee_authoritative(self) -> None:
        pano = odp.assignee_execution_panorama(
            {
                "assignee": "codex",
                "execution_lane": "codex_interactive",
                "execution_policy": "local_first",
                "preferred_model": "local-first-handoff",
                "payload": {"interaction_mode": "ide_handoff"},
            }
        )
        self.assertTrue(pano["assignee_authoritative"])
        self.assertEqual(pano["assignee"], "codex")
        self.assertTrue(pano["requires_ide_handoff_not_headless"])

    def test_interactive_local_alert_not_external_spend(self) -> None:
        env = {
            "task_id": "ops_x",
            "preferred_provider": "antigravity",
            "execution_lane": "antigravity_interactive",
            "do_not_auto_dispatch": True,
            "payload": {"allow_cloud_inference": False},
        }
        binding = eb.resolve_execution_binding(env)
        kind = eb.classify_owner_whatsapp_alert(binding, env)
        self.assertEqual(kind, "interactive_local")


if __name__ == "__main__":
    unittest.main()