import unittest
from unittest.mock import patch

from raphiia_openai.agents import ag59_dmx_artnet_orchestrator as ag59


class DMXComposeSceneTests(unittest.TestCase):
    def test_compose_posts_to_backend_with_long_timeout(self):
        seen: dict = {}

        def fake_request(method, path, payload=None, timeout=None):
            seen["timeout"] = timeout
            seen["path"] = path
            return {
                "ok": True,
                "scene": "jardin_nebulosa",
                "definition": {"label": "Demo", "loops": 1, "steps": []},
                "composer_notes": ["fallback_chase"],
            }

        with patch.object(ag59, "_request_json", side_effect=fake_request):
            result = ag59.dmx_set_scene(
                "jardin_nebulosa",
                prompt="jardín nebulosa con pulpos rosados y beams cian",
                compose_name="jardin_nebulosa",
            )
        self.assertTrue(result["ok"])
        self.assertEqual(seen["path"], "/api/scenes/compose")
        self.assertGreaterEqual(float(seen["timeout"]), 60.0)


if __name__ == "__main__":
    unittest.main()