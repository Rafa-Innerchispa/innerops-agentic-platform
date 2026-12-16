"""Transport fallback: AMD vLLM unreachable → Intel Ollama (canonical raphiia_openai router)."""
from __future__ import annotations

import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import inneros_core_runtime.local_model_router as lmr
from raphiia_openai import local_model_router as shim_lmr


def _router_modules():
    # After the router alias, both import paths are the same module object.
    if lmr is shim_lmr:
        return (lmr,)
    return (lmr, shim_lmr)


def _patch_router(stack: ExitStack, name: str, **patch_kwargs):
    mock = None
    for mod in _router_modules():
        mock = stack.enter_context(patch.object(mod, name, **patch_kwargs))
    return mock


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
        with ExitStack() as stack:
            mock_failover = _patch_router(
                stack, "_safe_local_failover", return_value=failover_result
            )
            _patch_router(stack, "local_model_health", return_value={"ok": True})
            _patch_router(
                stack,
                "_http_ok",
                side_effect=lambda url: {"ok": "/v1/models" not in url},
            )
            _patch_router(stack, "classify_task_runtime", return_value=classify)
            out = lmr.run_local_model(task_type="coding", prompt="ping")

        self.assertTrue(out.get("ok"))
        self.assertIsNotNone(mock_failover)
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
        with ExitStack() as stack:
            mock_failover = _patch_router(
                stack, "_safe_local_failover", return_value=failover_result
            )
            _patch_router(stack, "local_model_health", return_value={"ok": True})
            _patch_router(stack, "_http_ok", return_value={"ok": True})
            _patch_router(stack, "classify_task_runtime", return_value=classify)
            _patch_router(stack, "_vllm_chat", return_value={"ok": False, "error": "vllm_unavailable"})
            result = lmr.run_local_model(task_type="coding", prompt="test")

        self.assertTrue(result["ok"])
        self.assertIsNotNone(mock_failover)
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
        with ExitStack() as stack:
            mock_failover = _patch_router(
                stack, "_safe_local_failover", return_value=failover_result
            )
            _patch_router(stack, "local_model_health", return_value={"ok": True})
            _patch_router(
                stack,
                "_http_ok",
                side_effect=lambda url: {"ok": "/v1/models" not in url},
            )
            _patch_router(stack, "classify_task_runtime", return_value=classify)
            result = lmr.run_local_model(task_type="coding", prompt="test")

        self.assertFalse(result["ok"])
        self.assertIsNotNone(mock_failover)
        self.assertEqual(result["error"], "intel_ollama_no_models")
        self.assertFalse(result["external_needed"])
        mock_failover.assert_called_once()


if __name__ == "__main__":
    unittest.main()