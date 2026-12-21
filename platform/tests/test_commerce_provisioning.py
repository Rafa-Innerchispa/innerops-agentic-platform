from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from inneros_commerce.provisioning import provision_from_order


def test_access_one_provision_resolves_for_baires_tenant() -> None:
    out = provision_from_order(
        {
            "tenant_id": "baires",
            "seller_entity": "ent_innerchispa",
            "lines": [{"sku": "SKU-WEB-LAUNCH"}],
        }
    )
    assert out["launches"][0]["module_id"] == "access_one"
    assert out["launches"][0]["status"] == "launch_context_resolved"


def test_innerchispa_commerce_sku_resolves_commerce_ops() -> None:
    out = provision_from_order(
        {
            "tenant_id": "innerchispa",
            "seller_entity": "ent_innerchispa",
            "lines": [{"sku": "SKU-CONNECT-BIZ"}],
        }
    )
    assert out["launches"][0]["module_id"] == "commerce_ops"
    assert out["launches"][0]["status"] == "launch_context_resolved"


def test_storefront_llc_order_provisions_innerchispa_tenant() -> None:
    out = provision_from_order(
        {
            "tenant_id": "storefront",
            "seller_entity": "ent_innerchispa",
            "lines": [{"sku": "SKU-CONNECT-BIZ"}],
        }
    )
    assert out["tenant_id"] == "innerchispa"
    assert out["launches"][0]["module_id"] == "commerce_ops"
    assert out["launches"][0]["tenant_id"] == "innerchispa"
    assert out["launches"][0]["status"] == "launch_context_resolved"


def test_storefront_real_sku_keeps_explicit_empty_module_mapping() -> None:
    out = provision_from_order(
        {
            "tenant_id": "storefront",
            "seller_entity": "ent_innerchispa",
            "lines": [{"sku": "SKU-CONNECT-BIZ-SETUP"}],
        }
    )
    assert out["tenant_id"] == "innerchispa"
    assert out["module_ids"] == []
    assert out["launches"] == []
