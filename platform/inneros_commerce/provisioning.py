from __future__ import annotations

from typing import Any

from inneros_core_runtime.product_modules import (
    MODULES,
    PrincipalContext,
    ProductRoutingError,
    resolve_module_launch,
)

# SKU → product module id (server-side; never trust client).
SKU_TO_MODULE: dict[str, str] = {
    "SKU-WEB-LAUNCH": "access_one",
    "SKU-CONNECT-BIZ": "commerce_ops",
    "SKU-PCD-SUPPORT": "quoteops",
}

TENANT_BY_SELLER: dict[str, str] = {
    "ent_innerchispa": "innerchispa",
    "ent_pcdoctor": "pcdoctor",
}


def provision_from_order(
    order: dict[str, Any],
    *,
    principal_id: str = "commerce-provisioner",
    roles: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Post-payment entitlement handoff to Product Modules registry (no duplicate tenant factory)."""
    seller = str(order.get("seller_entity", ""))
    tenant_id = str(order.get("tenant_id") or TENANT_BY_SELLER.get(seller, ""))
    # Public storefront buyers are not a product tenant. InnerChispa LLC Stripe
    # sales settle into the InnerChispa tenant; the buyer's own tenant/profile
    # is created later by onboarding, never by trusting a browser tenant value.
    if tenant_id in ("storefront", "buyer_self_service"):
        tenant_id = TENANT_BY_SELLER.get(seller, tenant_id)
    lines = order.get("lines") or []
    skus = [str(line.get("sku") or line) for line in lines]
    module_ids: list[str] = []
    launches: list[dict[str, Any]] = []
    principal = PrincipalContext(
        principal_id=principal_id,
        tenant_id=tenant_id,
        roles=roles or frozenset({"admin"}),
        platform_support=True,
        support_tenant_ids=frozenset({tenant_id, "pcdoctor", "innerchispa", "baires"}),
    )
    for sku in skus:
        mid = SKU_TO_MODULE.get(sku)
        if not mid:
            continue
        module_ids.append(mid)
        if mid not in MODULES:
            launches.append({"sku": sku, "module_id": mid, "status": "module_not_registered"})
            continue
        try:
            ctx = resolve_module_launch(
                principal,
                mid,
                requested_tenant_id=tenant_id,
            )
            launches.append(
                {
                    "sku": sku,
                    "module_id": ctx.module_id,
                    "route_name": ctx.route_name,
                    "tenant_id": ctx.tenant_id,
                    "storage_namespace": ctx.storage_namespace,
                    "status": "launch_context_resolved",
                }
            )
        except ProductRoutingError as exc:
            launches.append({"sku": sku, "module_id": mid, "status": "routing_error", "detail": str(exc)})

    return {
        "tenant_id": tenant_id,
        "module_ids": module_ids,
        "launches": launches,
        "simulation_only": False,
    }
