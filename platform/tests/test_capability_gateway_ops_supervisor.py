"""OPS supervisor capabilities register on gateway import."""

from __future__ import annotations

from inneros_core_runtime.capability_gateway import capability_describe, capability_search

EXPECTED_OPS_SUPERVISOR = {
    "ops.supervisor.memory.get.v1",
    "ops.supervisor.memory.upsert.v1",
    "ops.review.run_independent.v1",
    "ops.review.submit_verdict.v1",
    "ops.review.reopen.v1",
}


def test_five_ops_supervisor_capabilities_registered() -> None:
    for cap_id in sorted(EXPECTED_OPS_SUPERVISOR):
        desc = capability_describe(cap_id)
        assert desc.get("ok") is True, cap_id
        manifest = desc.get("capability") or {}
        assert manifest.get("capability_id") == cap_id
        assert manifest.get("domain") == "coordination"


def test_capability_search_finds_ops_review_caps() -> None:
    res = capability_search("ops.review", max_results=20)
    assert res.get("ok") is True
    found = {str(c.get("capability_id")) for c in res.get("capabilities", [])}
    assert {"ops.review.run_independent.v1", "ops.review.submit_verdict.v1", "ops.review.reopen.v1"}.issubset(found)