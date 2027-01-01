from __future__ import annotations

import sys
import unittest
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import capability_gateway, chatgpt_governed_catalog, mcp_profiles
from inneros_core_runtime.capability_gateway_chatgpt_products import register_chatgpt_product_capabilities


class ChatGPTGovernedCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        register_chatgpt_product_capabilities()

    def test_chatgpt_compact_budget_unchanged(self) -> None:
        profile = mcp_profiles.get_profile("chatgpt_compact")
        self.assertTrue(profile["ok"])
        self.assertEqual(profile["tool_count"], 25)
        self.assertEqual(profile["max_tools"], 25)
        validation = mcp_profiles.validate_profiles()
        self.assertTrue(validation["ok"])

    def test_device_fabric_and_access_one_profiles_validate(self) -> None:
        for name in ("device_fabric_read", "access_one_read"):
            profile = mcp_profiles.get_profile(name)
            self.assertTrue(profile["ok"], name)
            self.assertLessEqual(profile["tool_count"], profile["max_tools"])

    def test_governed_catalog_lists_three_products(self) -> None:
        catalog = chatgpt_governed_catalog.full_catalog()
        self.assertTrue(catalog["ok"])
        ids = {p["product_id"] for p in catalog["products"]}
        self.assertEqual(ids, {"access_one", "device_fabric", "second_brain"})
        self.assertEqual(catalog["gateway"]["owner"], "RAFAEL")
        self.assertIn("mcp.pcdoctor.ai", catalog["gateway"]["public_router_url"])

    def test_capability_invoke_governed_catalog(self) -> None:
        out = capability_gateway.capability_invoke("governed.catalog.products.v1", {}, context={})
        self.assertTrue(out["ok"])
        self.assertEqual(
            out["result"]["catalog_version"],
            chatgpt_governed_catalog.CATALOG_VERSION,
        )

    def test_access_one_launch_baires(self) -> None:
        out = capability_gateway.capability_invoke(
            "buildings.access_one.launch.v1",
            {"tenant_id": "baires", "principal_id": "certify"},
            context={},
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["result"]["module_id"], "access_one")
        self.assertEqual(
            out["result"]["governance"]["ide_ops_interference"],
            "forbidden_without_ops_order",
        )

    def test_device_fabric_catalog_read_only_policy(self) -> None:
        out = capability_gateway.capability_invoke("device.fabric.catalog.v1", {}, context={})
        self.assertTrue(out["ok"])
        self.assertEqual(out["result"]["mutation_policy"]["mode"], "read_only")
        self.assertIn("device_fabric_health", out["result"]["compact_profile_tools"])

    def test_second_brain_contract_reserved_ids(self) -> None:
        out = capability_gateway.capability_invoke("memory.second_brain.contract.v1", {}, context={})
        self.assertTrue(out["ok"])
        reserved = {c["capability_id"] for c in out["result"]["reserved_capabilities"]}
        self.assertIn("memory.second_brain.search.v1", reserved)

    def test_second_brain_status_blocks_live(self) -> None:
        out = capability_gateway.capability_invoke(
            "memory.second_brain.status.v1",
            {"live": True},
            context={},
        )
        self.assertFalse(out["ok"])
        self.assertEqual(out["result"]["error"], "live_recall_requires_owner_approval")

    def test_capability_search_finds_governed_catalog(self) -> None:
        hits = capability_gateway.capability_search("access one buildings", max_results=12)
        ids = {h["capability_id"] for h in hits.get("capabilities", [])}
        self.assertIn("buildings.access_one.launch.v1", ids)
        self.assertIn("governed.catalog.products.v1", ids)


if __name__ == "__main__":
    unittest.main()