"""Transport fallback: AMD vLLM unreachable → Intel Ollama (canonical raphiia_openai router)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import inneros_core_runtime.local_model_router as lmr
from raphiia_openai import local_model_router as shim_lmr


def _router_module():
    """Always patch the live module object (pytest may reload the router)."""
    return sys.modules["inneros_core_runtime.local_model_router"]


class LocalModelRouterFallbackTests(unittest.TestCase):
    def test_scheduler_uses_active_canonical_router_from_shim(self):
        from inneros_core_runtime import dev_swarm_scheduler as scheduler

        self.assertIs(scheduler.local_model_router, shim_lmr)
        self.assertIs(lmr, shim_lmr)
        self.assertEqual(Path(shim_lmr.__file__).parent.name, "inneros_core_runtime")
        self.assertTrue(callable(getattr(lmr, "_safe_local_failover", None)))

    def test_amd_vllm_unreachable_uses_ollama_fallback(self):
        classify = {
            "task_type": "coding",
            "recommended_model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "recommended_provider": "local-amd-5",
            "recommended_backend": "vllm",
            "reason": "test",
        }
        failover_result = {
            "ok": True,
            "runtime": "local_model",
            "response": "ok",
            "fallback_reason": "amd_vllm_unreachable",
        }
        router = _router_module()
        mock_failover = MagicMock(return_value=failover_result)
        with patch.dict(
            router.__dict__,
            {
                "classify_task_runtime": MagicMock(return_value=classify),
                "_http_ok": MagicMock(
                    side_effect=lambda url: {"ok": "/v1/models" not in url}
                ),
                "local_model_health": MagicMock(return_value={"ok": True}),
                "_safe_local_failover": mock_failover,
            },
        ):
            out = router.run_local_model(task_type="coding", prompt="ping")

        self.assertTrue(out.get("ok"))
        mock_failover.assert_called_once()
        self.assertEqual(
            mock_failover.call_args.kwargs["fallback_reason"],
            "amd_vllm_unreachable",
        )

    def test_vllm_generation_failure_uses_intel_ollama(self):
        classify = {
            "task_type": "coding",
            "recommended_model": "amd-qwen",
            "recommended_provider": "local-amd-5",
            "recommended_backend": "vllm",
            "reason": "test",
        }
        failover_result = {
            "ok": True,
            "runtime": "local_model",
            "selected_node": "intel",
            "response": "fallback generated",
            "fallback_reason": "amd_vllm_generation_failed",
        }
        router = _router_module()
        mock_failover = MagicMock(return_value=failover_result)
        with patch.dict(
            router.__dict__,
            {
                "classify_task_runtime": MagicMock(return_value=classify),
                "_http_ok": MagicMock(return_value={"ok": True}),
                "local_model_health": MagicMock(return_value={"ok": True}),
                "_vllm_chat": MagicMock(return_value={"ok": False, "error": "vllm_unavailable"}),
                "_safe_local_failover": mock_failover,
            },
        ):
            result = router.run_local_model(task_type="coding", prompt="test")

        self.assertTrue(result["ok"])
        self.assertEqual(result["selected_node"], "intel")
        self.assertEqual(
            mock_failover.call_args.kwargs["fallback_reason"],
            "amd_vllm_generation_failed",
        )

    def test_failed_fallback_remains_fail_closed(self):
        classify = {
            "task_type": "coding",
            "recommended_model": "amd-qwen",
            "recommended_provider": "local-amd-5",
            "recommended_backend": "vllm",
            "reason": "test",
        }
        failover_result = {
            "ok": False,
            "error": "intel_ollama_no_models",
            "external_needed": False,
        }
        router = _router_module()
        mock_failover = MagicMock(return_value=failover_result)
        with patch.dict(
            router.__dict__,
            {
                "classify_task_runtime": MagicMock(return_value=classify),
                "_http_ok": MagicMock(
                    side_effect=lambda url: {"ok": "/v1/models" not in url}
                ),
                "local_model_health": MagicMock(return_value={"ok": True}),
                "_safe_local_failover": mock_failover,
            },
        ):
            result = router.run_local_model(task_type="coding", prompt="test")

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "intel_ollama_no_models")
        self.assertFalse(result["external_needed"])
        mock_failover.assert_called_once()


if __name__ == "__main__":
    unittest.main()