from pathlib import Path
import ast
import sys
import unittest
from unittest.mock import patch

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from raphiia_openai import a2a_agent_registry
from raphiia_openai.agents import agent_catalog
from raphiia_openai.agents import ag59_dmx_artnet_orchestrator as ag59
from raphiia_openai.agents.pool_agent_runners import get_runner_registry


class DMXAG59RuntimeTests(unittest.TestCase):
    def test_agent_id_is_collision_free_and_runnable(self):
        self.assertEqual(agent_catalog.AGENT_CATALOG["AG-59"]["display_name"], "DMX Orchestrator")
        self.assertIn("AG-59", get_runner_registry())
        self.assertNotEqual(agent_catalog.AGENT_CATALOG["AG-59"]["display_name"], "Backlog Steward")

    def test_ag32_remains_master_mult_protocol_parent(self):
        self.assertIn("multi-protocolo", agent_catalog.AGENT_CATALOG["AG-32"]["role"])

    def test_status_is_sanitized(self):
        raw = {
            "ok": True,
            "status": "online",
            "target_ip": "10.0.0.10",
            "universe": 1,
            "current_effect": "rainbow",
            "running": True,
        }
        with patch.object(ag59, "_request_json", return_value=raw):
            result = ag59.dmx_status()
        self.assertTrue(result["ok"])
        self.assertEqual(result["current_scene"], "rainbow")
        self.assertNotIn("target_ip", result)
        self.assertNotIn("universe", result)
        self.assertNotIn("10.0.0.10", str(result))

    def test_scene_allowlist_maps_marketing_aliases(self):
        calls = []

        def fake_request(method, path, payload=None):
            calls.append((method, path, payload))
            return {"ok": True}

        with patch.object(ag59, "_request_json", side_effect=fake_request):
            purple = ag59.dmx_set_scene("morado UV")
            red = ag59.dmx_set_scene("rojo sangre")
            rainbow = ag59.dmx_set_scene("rainbow")

        self.assertEqual(purple["scene"], "morado_uv")
        self.assertEqual(red["scene"], "rojo_sangre")
        self.assertEqual(rainbow["scene"], "rainbow")
        self.assertEqual(calls[0][1], "/api/color")
        self.assertEqual(calls[0][2]["target"], "todas")
        self.assertEqual(calls[2][1], "/api/scene")

    def test_unsupported_raw_scene_fails_closed_without_backend_call(self):
        with patch.object(ag59, "_request_json") as backend:
            result = ag59.dmx_set_scene("channel 1 full")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unsupported_scene")
        backend.assert_not_called()

    def test_backend_advertised_dynamic_scene_is_allowed_and_executed(self):
        calls = []

        def fake_request(method, path, payload=None):
            calls.append((method, path, payload))
            if method == "GET" and path == "/api/status":
                return {
                    "ok": True,
                    "status": "online",
                    "supported_scenes": ["rainbow", "aurora_verde_demo"],
                }
            if method == "POST" and path == "/api/scene":
                return {"ok": True, "effect": payload["mode"]}
            raise AssertionError((method, path, payload))

        with patch.object(ag59, "_request_json", side_effect=fake_request):
            result = ag59.dmx_set_scene("aurora_verde_demo")

        self.assertTrue(result["ok"])
        self.assertEqual(result["scene"], "aurora_verde_demo")
        self.assertEqual(calls[0], ("GET", "/api/status", None))
        self.assertEqual(calls[1][0:2], ("POST", "/api/scene"))
        self.assertEqual(calls[1][2]["mode"], "aurora_verde_demo")

    def test_compose_scene_posts_to_backend(self):
        calls = []

        def fake_request(method, path, payload=None):
            calls.append((method, path, payload))
            if method == "POST" and path == "/api/scenes/compose":
                return {
                    "ok": True,
                    "scene": "pulpos_cian_demo",
                    "definition": {"label": "Pulpos cian"},
                    "playback": {"ok": True, "dynamic": True},
                }
            raise AssertionError((method, path, payload))

        with patch.object(ag59, "_request_json", side_effect=fake_request):
            result = ag59.dmx_compose_scene("pulpos en cian brillante")

        self.assertTrue(result["ok"])
        self.assertEqual(result["scene"], "pulpos_cian_demo")
        self.assertEqual(calls[0][1], "/api/scenes/compose")
        self.assertIn("pulpos", calls[0][2]["prompt"])

    def test_set_scene_prompt_delegates_to_compose(self):
        with patch.object(ag59, "dmx_compose_scene", return_value={"ok": True, "action": "scene_composed"}) as compose:
            result = ag59.dmx_set_scene(prompt="infierno en pulpos")
        compose.assert_called_once()
        self.assertTrue(result["ok"])

    def test_unadvertised_dynamic_scene_fails_closed_without_physical_post(self):
        calls = []

        def fake_request(method, path, payload=None):
            calls.append((method, path, payload))
            return {"ok": True, "status": "online", "supported_scenes": ["rainbow"]}

        with patch.object(ag59, "_request_json", side_effect=fake_request):
            result = ag59.dmx_set_scene("totally_new_scene")

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unsupported_scene")
        self.assertEqual(calls, [("GET", "/api/status", None)])

    def test_status_and_setter_share_backend_dynamic_catalog(self):
        def fake_request(method, path, payload=None):
            if method == "GET" and path == "/api/status":
                return {
                    "ok": True,
                    "status": "online",
                    "current_effect": None,
                    "running": False,
                    "supported_scenes": ["aurora_verde_demo"],
                }
            if method == "POST" and path == "/api/scene":
                return {"ok": True, "effect": payload["mode"]}
            raise AssertionError((method, path, payload))

        with patch.object(ag59, "_request_json", side_effect=fake_request):
            status = ag59.dmx_status()
            applied = ag59.dmx_set_scene("aurora_verde_demo")

        self.assertIn("aurora_verde_demo", status["safe_scenes"])
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["scene"], "aurora_verde_demo")

    def test_casual_text_never_changes_physical_state(self):
        with patch.object(ag59, "_request_json") as backend:
            result = ag59.run_dmx_orchestrator("hello, how are you?", dry_run=False)
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "none")
        backend.assert_not_called()

    def test_a2a_projection_contains_ag59(self):
        cards = a2a_agent_registry.catalog_agent_cards()
        self.assertIn("AG-59", cards)
        self.assertEqual(cards["AG-59"]["metadata"]["domain"], "home")
        self.assertTrue(cards["AG-59"]["metadata"]["local_first"])

    def test_pulpos_giro_360_composes_named_scene(self):
        with patch.object(ag59, "dmx_compose_scene", return_value={"ok": True, "verified_backend_ack": True, "scene": "pulpos_giro_360"}) as compose:
            result = ag59.dmx_set_scene("pulpos giro 360")
        self.assertTrue(result["ok"])
        compose.assert_called_once()
        kwargs = compose.call_args.kwargs
        self.assertEqual(kwargs.get("name"), "pulpos_giro_360")
        self.assertTrue(kwargs.get("play"))

    def test_mcp_surface_declares_only_safe_high_level_dmx_tools(self):
        source = (PLATFORM_ROOT / "inneros_core_runtime" / "mcp_server.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        self.assertTrue({"dmx_status", "dmx_set_scene", "dmx_blackout"}.issubset(functions))
        self.assertNotIn("dmx_set_channel", functions)
        self.assertNotIn("dmx_set_universe", functions)


if __name__ == "__main__":
    unittest.main()
