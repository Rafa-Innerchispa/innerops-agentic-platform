from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

COL_COMMERCE_ENTITLEMENTS = "commerce_entitlements_ledger"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def persist_entitlement(
    *,
    entitlement_id: str,
    order_id: str,
    tenant_id: str,
    seller_entity: str,
    module_ids: list[str],
    provision: dict[str, Any],
    buyer_email: str,
    conn: Any,
) -> dict[str, Any]:
    """SQLite row (authoritative for commerce) + optional Mongo mirror for platform ops."""
    record = {
        "entitlement_id": entitlement_id,
        "order_id": order_id,
        "tenant_id": tenant_id,
        "seller_entity": seller_entity,
        "module_ids_json": json.dumps(module_ids),
        "provision_json": json.dumps(provision),
        "buyer_email": buyer_email.lower(),
        "status": "active",
        "created_at": _now(),
    }
    conn.execute(
        """
        INSERT OR IGNORE INTO commerce_entitlements (
            entitlement_id, order_id, tenant_id, seller_entity,
            module_ids_json, provision_json, buyer_email, status, created_at
        ) VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            record["entitlement_id"],
            record["order_id"],
            record["tenant_id"],
            record["seller_entity"],
            record["module_ids_json"],
            record["provision_json"],
            record["buyer_email"],
            record["status"],
            record["created_at"],
        ),
    )
    mirror = mirror_entitlement_to_mongo(record, provision=provision, module_ids=module_ids)
    return {**record, "mongo_mirror": mirror}


def mirror_entitlement_to_mongo(
    record: dict[str, Any],
    *,
    provision: dict[str, Any],
    module_ids: list[str],
) -> dict[str, Any]:
    try:
        from raphiia_openai import mongo_store

        db = mongo_store.get_database()
        if db is None:
            return {"ok": False, "reason": "mongo_unavailable"}
        doc = {
            "_id": record["entitlement_id"],
            "order_id": record["order_id"],
            "tenant_id": record["tenant_id"],
            "seller_entity": record["seller_entity"],
            "module_ids": module_ids,
            "provision": provision,
            "buyer_email": record["buyer_email"],
            "status": record["status"],
            "created_at": record["created_at"],
            "source": "inneros_commerce",
        }
        db[COL_COMMERCE_ENTITLEMENTS].replace_one({"_id": doc["_id"]}, doc, upsert=True)
        return {"ok": True, "collection": COL_COMMERCE_ENTITLEMENTS}
    except Exception as exc:  # noqa: BLE001 — mirror must not block fulfillment
        logger.debug("commerce entitlement mongo mirror skipped: %s", exc)
        return {"ok": False, "reason": str(exc)}


def list_entitlements_for_tenant(conn: Any, tenant_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT entitlement_id, order_id, tenant_id, seller_entity,
               module_ids_json, provision_json, buyer_email, status, created_at
        FROM commerce_entitlements
        WHERE tenant_id=?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (tenant_id, limit),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["module_ids"] = json.loads(item.pop("module_ids_json"))
        item["provision"] = json.loads(item.pop("provision_json"))
        out.append(item)
    return out