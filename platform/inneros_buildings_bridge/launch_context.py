from __future__ import annotations

from typing import Any

from inneros_core_runtime.product_modules import (
    PrincipalContext,
    ProductRoutingError,
    resolve_module_launch,
)


def resolve_access_one_launch(
    *,
    principal_id: str,
    tenant_id: str,
    roles: frozenset[str] | None = None,
    requested_tenant_id: str | None = None,
) -> dict[str, Any]:
    """Read-only handoff for Access One PWA / edge — uses canonical product_modules registry."""
    principal = PrincipalContext(
        principal_id=principal_id,
        tenant_id=tenant_id,
        roles=roles or frozenset({"admin"}),
        platform_support=True,
        support_tenant_ids=frozenset({tenant_id, "baires", "innerchispa", "bellini", "pcdoctor"}),
    )
    try:
        ctx = resolve_module_launch(
            principal,
            "access_one",
            requested_tenant_id=requested_tenant_id or tenant_id,
        )
        return {
            "ok": True,
            "module_id": ctx.module_id,
            "route_name": ctx.route_name,
            "tenant_id": ctx.tenant_id,
            "storage_namespace": ctx.storage_namespace,
            "repository": "Rafa-Innerchispa/inneros-buildings-access-one",
        }
    except ProductRoutingError as exc:
        return {"ok": False, "error": "routing_error", "detail": str(exc)}