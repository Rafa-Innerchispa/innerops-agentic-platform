"""Regression: audiovisual Studio OPS must not run platform pytest."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from inneros_core_runtime import ops_studio_render_routing as osr
from inneros_core_runtime import temporal_bounded_executor as tbe


class OpsStudioRenderRoutingTests(unittest.TestCase):
    def test_baeb4_shape_task_selects_render_preflight(self) -> None:
        task = {
            "task_id": "ops_baeb4c6a8c3a",
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "assignee": "dev_swarm",
            "title": "InnerSpark clip MP4 AMD",
            "objective": "Render episodio InnerSpark MP4 con narration XTTS",
            "task_class": "implementation",
        }
        self.assertTrue(osr.is_studio_render_task(task))
        cmd = tbe._default_verify_command(task)
        self.assertEqual(cmd, list(osr.STUDIO_RENDER_PREFLIGHT))
        self.assertNotIn("test_temporal_bounded_executor", " ".join(cmd))

    def test_foreign_platform_pytest_not_used_for_studio_repo(self) -> None:
        task = {
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "objective": "video mp4 deliverable",
        }
        cmd = tbe._default_verify_command(task)
        self.assertEqual(cmd[-1], "scripts/render_episode.py")

    def test_baeb4_comfy_mention_does_not_block_without_wan_flag(self) -> None:
        task = {
            "task_id": "ops_baeb4c6a8c3a",
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "objective": "Usar ComfyUI en Intel si AMD no tiene modelo; entregar MP4 local",
            "payload": {"deliverable_type": "mp4"},
        }
        with patch.dict(os.environ, {"INNEROS_COMFY_WAN_READY": ""}, clear=False):
            self.assertIsNone(osr.render_engine_blocker(task))

    def test_engine_blocker_when_wan_required_and_not_ready(self) -> None:
        task = {
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "objective": "Render Wan 2.2 ComfyUI InnerSpark",
            "payload": {"require_comfy_wan": True},
        }
        with patch.dict(os.environ, {"INNEROS_COMFY_WAN_READY": ""}, clear=False):
            block = osr.render_engine_blocker(task)
        self.assertIsNotNone(block)
        self.assertEqual(block["blocker"], "studio_engine_not_ready")
        self.assertIn("voice_c957f3d43e01", block["owner_next_action"])

    def test_web_studio_qwen_task_is_not_render_route(self) -> None:
        task = {
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "objective": "Integrar Qwen vLLM en AMD con MCP para ChatGPT Web Studio",
            "task_class": "coding",
        }
        self.assertFalse(osr.is_studio_render_task(task))

    def test_bounded_executor_runs_studio_preflight_command(self) -> None:
        envelope = {
            "task_id": "ops_studio_route",
            "repo": "Rafa-Innerchispa/inneros-local-studio",
            "task_class": "media",
            "assignee": "dev_swarm",
            "objective": "InnerSpark MP4",
        }
        with TemporaryDirectory() as tmp:
            wt = Path(tmp)
            render = wt / "scripts" / "render_episode.py"
            render.parent.mkdir(parents=True)
            render.write_text("def main() -> None:\n    pass\n", encoding="utf-8")
            with (
                patch.object(tbe, "_ensure_repo_worktree", return_value=wt),
                patch.object(tbe, "objective_change_count", return_value=(0, [], [])),
                patch.object(tbe, "_git_diff_summary", return_value=(0, "")),
                patch(
                    "inneros_core_runtime.local_execution_plane.run_command_allowlisted",
                    return_value={
                        "ok": True,
                        "command_result": {"ok": True, "returncode": 0, "stdout": ""},
                    },
                ) as run_cmd,
            ):
                result = tbe.run_bounded_executor(envelope, str(wt), {})
            self.assertTrue(result["ok"], result)
            command = run_cmd.call_args.kwargs["command"]
            self.assertEqual(command, list(osr.STUDIO_RENDER_PREFLIGHT))


if __name__ == "__main__":
    unittest.main()