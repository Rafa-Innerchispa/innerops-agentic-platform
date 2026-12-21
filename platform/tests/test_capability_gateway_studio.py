"""Studio governed capabilities must ship in canonical main (survive fleet sync)."""

from __future__ import annotations

from inneros_core_runtime.capability_gateway import capability_describe, capability_search

EXPECTED_STUDIO_CAPABILITIES = {
    "studio.status.v1",
    "studio.qwen_infer.v1",
    "studio.script_generate.v1",
    "studio.media_generate.v1",
    "studio.job_query.v1",
    "studio.web_generate.v1",
    "studio.responsive_qa.v1",
    "studio.dev_lifecycle.v1",
}


def test_eight_studio_capabilities_registered_and_describable() -> None:
    for cap_id in sorted(EXPECTED_STUDIO_CAPABILITIES):
        desc = capability_describe(cap_id)
        assert desc.get("ok") is True, f"Missing capability: {cap_id}"
        manifest = desc.get("capability") or {}
        assert manifest.get("capability_id") == cap_id
        assert manifest.get("domain") == "audiovisual_studio"


def test_capability_search_studio_finds_all_eight() -> None:
    found: set[str] = set()
    res = capability_search("studio", max_results=20)
    assert res.get("ok") is True
    for item in res.get("capabilities", []):
        cid = str(item.get("capability_id") or "")
        if cid.startswith("studio."):
            found.add(cid)
    assert EXPECTED_STUDIO_CAPABILITIES.issubset(found)