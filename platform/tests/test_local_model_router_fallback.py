"""Transport fallback: AMD vLLM unreachable → Intel Ollama (canonical router)."""
from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import inneros_core_runtime.local_model_router as lmr
from raphiia_openai import local_model_router as shim_lmr

_ROUTER = "inneros_core_runtime.local_model_router"


class LocalModelRouterFallbackTests(unittest.TestCase):
    def test_scheduler_uses_active_canonical_router_from_shim(self):
        from inneros_core_runtime import dev_swarm_scheduler as scheduler

        self.assertIs(scheduler.local_model_router, shim_lmr)
        self.assertIs(lmr, shim_lmr)
        self.assertEqual(Path(shim_lmr.__file__).parent.name, "inneros_core_runtime")
        self.assertTrue(callable(getattr(lmr, "_safe_local_failover", None)))
        self.assertIn("preferred_node", inspect.signature(lmr.run_local_model).parameters)

    def test_amd_vllm_unreachable_uses_ollama_fallback(self):
        failover_result = {
            "ok": True,
            "runtime": "local_model",
            "response": "ok",
            "fallback_reason": "amd_vllm_unreachable",
        }
        mock_failover = MagicMock(return_value=failover_result)
        with (
            patch(f"{_ROUTER}._http_ok", side_effect=lambda url: {"ok": "/v1/models" not in url}),
            patch(f"{_ROUTER}.local_model_health", return_value={"ok": True}),
            patch(f"{_ROUTER}._safe_local_failover", mock_failover),
        ):
            out = lmr.run_local_model(
                task_type="coding",
                prompt="ping",
                preferred_node="amd",
            )

        self.assertTrue(out.get("ok"))
        mock_failover.assert_called_once()
        self.assertEqual(
            mock_failover.call_args.kwargs["fallback_reason"],
            "amd_vllm_unreachable",
        )

    def test_vllm_generation_failure_uses_intel_ollama(self):
        failover_result = {
            "ok": True,
            "runtime": "local_model",
            "selected_node": "intel",
            "response": "fallback generated",
            "fallback_reason": "amd_vllm_generation_failed",
        }
        mock_failover = MagicMock(return_value=failover_result)
        with (
            patch(f"{_ROUTER}._http_ok", return_value={"ok": True}),
            patch(f"{_ROUTER}.local_model_health", return_value={"ok": True}),
            patch(f"{_ROUTER}._vllm_chat", return_value={"ok": False, "error": "vllm_unavailable"}),
            patch(f"{_ROUTER}._safe_local_failover", mock_failover),
        ):
            result = lmr.run_local_model(
                task_type="coding",
                prompt="test",
                preferred_node="amd",
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["selected_node"], "intel")
        self.assertEqual(
            mock_failover.call_args.kwargs["fallback_reason"],
            "amd_vllm_generation_failed",
        )

    def test_failed_fallback_remains_fail_closed(self):
        failover_result = {
            "ok": False,
            "error": "intel_ollama_no_models",
            "external_needed": False,
        }
        mock_failover = MagicMock(return_value=failover_result)
        with (
            patch(f"{_ROUTER}._http_ok", side_effect=lambda url: {"ok": "/v1/models" not in url}),
            patch(f"{_ROUTER}.local_model_health", return_value={"ok": True}),
            patch(f"{_ROUTER}._safe_local_failover", mock_failover),
        ):
            result = lmr.run_local_model(
                task_type="coding",
                prompt="test",
                preferred_node="amd",
            )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "intel_ollama_no_models")
        self.assertFalse(result["external_needed"])
        mock_failover.assert_called_once()


if __name__ == "__main__":
    unittest.main()