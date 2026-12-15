from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

from inneros_commerce.money import d
from inneros_commerce.models import OrderStatus, PaymentStatus


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CommerceStore:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self._path = Path(db_path or ":memory:")
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
CREATE TABLE IF NOT EXISTS storefront_inquiries (
            request_id TEXT PRIMARY KEY, reference TEXT NOT NULL UNIQUE,
            payload_hash TEXT NOT NULL, product TEXT NOT NULL, channel TEXT NOT NULL,
            language TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL,
            company TEXT NOT NULL, location TEXT NOT NULL, needs TEXT NOT NULL,
            consent_version TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'received',
            created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commerce_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS storefront_inquiry_notices (
                request_id TEXT PRIMARY KEY REFERENCES storefront_inquiries(request_id) ON DELETE CASCADE,
                recipient TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL,
                lease_until REAL, claim_token TEXT, last_error TEXT,
                smtp_message_id TEXT, sent_at REAL
            );
            CREATE TABLE IF NOT EXISTS storefront_notice_worker (
                id INTEGER PRIMARY KEY CHECK(id=1), heartbeat REAL NOT NULL,
                configured INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commercial_orders (
                order_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                seller_entity TEXT NOT NULL,
                currency TEXT NOT NULL,
                subtotal TEXT NOT NULL,
                tax TEXT NOT NULL,
                total TEXT NOT NULL,
                lines_json TEXT NOT NULL,
                status TEXT NOT NULL,
                terms_version TEXT,
                buyer_email TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commercial_payments (
                payment_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL REFERENCES commercial_orders(order_id),
                provider TEXT NOT NULL,
                environment TEXT NOT NULL,
                status TEXT NOT NULL,
                expected_amount TEXT NOT NULL,
                expected_currency TEXT NOT NULL,
                provider_ref TEXT,
                idempotency_key TEXT UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS webhook_events (
                event_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                processed_at TEXT NOT NULL,
                outcome TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fulfillments (
                order_id TEXT PRIMARY KEY REFERENCES commercial_orders(order_id),
                entitlement_id TEXT NOT NULL,
                delivered_at TEXT NOT NULL,
                actor TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS guardian_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL,
                decision TEXT NOT NULL,
                risk_score INTEGER NOT NULL,
                reasons_json TEXT NOT NULL,
                context_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attempt_counters (
                bucket TEXT NOT NULL,
                window_key TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (bucket, window_key)
            );
            CREATE TABLE IF NOT EXISTS terms_acceptance (
                order_id TEXT PRIMARY KEY,
                terms_version TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                buyer_email TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commerce_entitlements (
                entitlement_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL UNIQUE,
                tenant_id TEXT NOT NULL,
                seller_entity TEXT NOT NULL,
                module_ids_json TEXT NOT NULL,
                provision_json TEXT NOT NULL,
                buyer_email TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chargeback_evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL,
                provider_event TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                stored_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS catalog_inventory (
                sku TEXT PRIMARY KEY,
                quantity INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payment_delivery_queue (
                delivery_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                payment_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                recipient TEXT NOT NULL,
                payment_url TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                sent_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT
            );
            CREATE TABLE IF NOT EXISTS commercial_quotes (
                quote_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                seller_entity TEXT NOT NULL,
                buyer_email TEXT NOT NULL,
                lines_json TEXT NOT NULL,
                notes TEXT,
                status TEXT NOT NULL,
                reference_code TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commerce_email_outbox (
                message_id TEXT PRIMARY KEY,
                template TEXT NOT NULL,
                recipient TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                provider_message_id TEXT,
                created_at TEXT NOT NULL,
                sent_at TEXT
            );
            """
        )
        cur = self._conn.execute("SELECT value FROM commerce_settings WHERE key='payments_enabled'")
        if cur.fetchone() is None:
            self._conn.execute(
                "INSERT INTO commerce_settings (key, value) VALUES ('payments_enabled','true')"
            )
        self._conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def new_order_id(self) -> str:
        return f"ord_{uuid.uuid4().hex[:16]}"

    def new_payment_id(self) -> str:
        return f"pay_{uuid.uuid4().hex[:16]}"

    def payments_enabled(self) -> bool:
        row = self._conn.execute(
            "SELECT value FROM commerce_settings WHERE key='payments_enabled'"
        ).fetchone()
        return (row["value"] if row else "true").lower() == "true"

    def set_payments_enabled(self, enabled: bool) -> None:
        with self.transaction():
            self._conn.execute(
                "INSERT OR REPLACE INTO commerce_settings (key, value) VALUES ('payments_enabled', ?)",
                ("true" if enabled else "false",),
            )

    def create_order(self, conn: sqlite3.Connection, order: dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO commercial_orders (
                order_id, tenant_id, seller_entity, currency, subtotal, tax, total,
                lines_json, status, terms_version, buyer_email, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                order["order_id"],
                order["tenant_id"],
                order["seller_entity"],
                order["currency"],
                order["subtotal"],
                order["tax"],
                order["total"],
                json.dumps(order["lines"]),
                order["status"],
                order.get("terms_version"),
                order.get("buyer_email"),
                order["created_at"],
                order["updated_at"],
            ),
        )

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM commercial_orders WHERE order_id=?", (order_id,)
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["lines"] = json.loads(data["lines_json"])
        data["subtotal"] = d(data["subtotal"])
        data["tax"] = d(data["tax"])
        data["total"] = d(data["total"])
        return data

    def update_order_status(self, conn: sqlite3.Connection, order_id: str, status: OrderStatus) -> None:
        conn.execute(
            "UPDATE commercial_orders SET status=?, updated_at=? WHERE order_id=?",
            (status.value, _now(), order_id),
        )

    def create_payment(self, conn: sqlite3.Connection, payment: dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO commercial_payments (
                payment_id, order_id, provider, environment, status,
                expected_amount, expected_currency, provider_ref, idempotency_key,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                payment["payment_id"],
                payment["order_id"],
                payment["provider"],
                payment["environment"],
                payment["status"],
                payment["expected_amount"],
                payment["expected_currency"],
                payment.get("provider_ref"),
                payment["idempotency_key"],
                payment["created_at"],
                payment["updated_at"],
            ),
        )

    def get_payment_by_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM commercial_payments WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone()
        return dict(row) if row else None

    def get_payment(self, payment_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM commercial_payments WHERE payment_id=?", (payment_id,)
        ).fetchone()
        return dict(row) if row else None

    def update_payment_status(
        self,
        conn: sqlite3.Connection,
        payment_id: str,
        status: PaymentStatus,
        provider_ref: str | None = None,
    ) -> None:
        conn.execute(
            """
            UPDATE commercial_payments
            SET status=?, provider_ref=COALESCE(?, provider_ref), updated_at=?
            WHERE payment_id=?
            """,
            (status.value, provider_ref, _now(), payment_id),
        )

    def record_webhook_once(self, conn: sqlite3.Connection, event_id: str, provider: str, payload_hash: str, outcome: str) -> bool:
        try:
            conn.execute(
                """
                INSERT INTO webhook_events (event_id, provider, payload_hash, processed_at, outcome)
                VALUES (?,?,?,?,?)
                """,
                (event_id, provider, payload_hash, _now(), outcome),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def fulfillment_exists(self, order_id: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM fulfillments WHERE order_id=?", (order_id,)).fetchone()
        return row is not None

    def record_fulfillment(self, conn: sqlite3.Connection, order_id: str, entitlement_id: str, actor: str) -> bool:
        try:
            conn.execute(
                """
                INSERT INTO fulfillments (order_id, entitlement_id, delivered_at, actor)
                VALUES (?,?,?,?)
                """,
                (order_id, entitlement_id, _now(), actor),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def bump_attempt(self, conn: sqlite3.Connection, bucket: str, window_key: str, limit: int) -> tuple[int, bool]:
        row = conn.execute(
            "SELECT count FROM attempt_counters WHERE bucket=? AND window_key=?",
            (bucket, window_key),
        ).fetchone()
        count = int(row["count"]) + 1 if row else 1
        conn.execute(
            """
            INSERT INTO attempt_counters (bucket, window_key, count, updated_at)
            VALUES (?,?,?,?)
            ON CONFLICT(bucket, window_key) DO UPDATE SET count=?, updated_at=?
            """,
            (bucket, window_key, count, _now(), count, _now()),
        )
        return count, count <= limit

    def seed_catalog_inventory(self, sku: str, quantity: int) -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO catalog_inventory (sku, quantity) VALUES (?,?)
                ON CONFLICT(sku) DO UPDATE SET quantity=excluded.quantity
                """,
                (sku, quantity),
            )

    def reserve_inventory(self, conn: sqlite3.Connection, sku: str, qty: int) -> bool:
        row = conn.execute("SELECT quantity FROM catalog_inventory WHERE sku=?", (sku,)).fetchone()
        if row is None:
            return True
        available = int(row["quantity"])
        if available < qty:
            return False
        conn.execute(
            "UPDATE catalog_inventory SET quantity = quantity - ? WHERE sku=?",
            (qty, sku),
        )
        return True

    def list_entitlements(self, tenant_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        from inneros_commerce.entitlements import list_entitlements_for_tenant

        return list_entitlements_for_tenant(self._conn, tenant_id, limit=limit)

    def store_chargeback_evidence(self, conn: sqlite3.Connection, order_id: str, provider_event: str, payload: dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO chargeback_evidence (order_id, provider_event, payload_json, stored_at)
            VALUES (?,?,?,?)
            """,
            (order_id, provider_event, json.dumps(payload), _now()),
        )

    def audit_guardian(self, scope: str, decision: str, risk_score: int, reasons: list[str], context: dict[str, Any]) -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO guardian_audit (scope, decision, risk_score, reasons_json, context_json, created_at)
                VALUES (?,?,?,?,?,?)
                """,
                (scope, decision, risk_score, json.dumps(reasons), json.dumps(context), _now()),
            )

    def record_terms(self, conn: sqlite3.Connection, order_id: str, terms_version: str, buyer_email: str) -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO terms_acceptance (order_id, terms_version, accepted_at, buyer_email)
            VALUES (?,?,?,?)
            """,
            (order_id, terms_version, _now(), buyer_email.lower()),
        )

    def enqueue_payment_delivery(
        self,
        conn: sqlite3.Connection,
        *,
        order_id: str,
        payment_id: str,
        recipient: str,
        payment_url: str,
        channel: str = "email",
    ) -> str:
        import uuid

        delivery_id = f"del_{uuid.uuid4().hex[:16]}"
        conn.execute(
            """
            INSERT INTO payment_delivery_queue (
                delivery_id, order_id, payment_id, channel, recipient,
                payment_url, status, created_at
            ) VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                delivery_id,
                order_id,
                payment_id,
                channel,
                recipient.lower(),
                payment_url,
                "pending",
                _now(),
            ),
        )
        return delivery_id

    def get_payment_delivery_url(self, payment_id: str) -> str | None:
        row = self._conn.execute(
            """
            SELECT payment_url FROM payment_delivery_queue
            WHERE payment_id=? ORDER BY created_at DESC LIMIT 1
            """,
            (payment_id,),
        ).fetchone()
        return str(row["payment_url"]) if row else None

    def list_pending_payment_deliveries(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT * FROM payment_delivery_queue
            WHERE status='pending'
            ORDER BY created_at ASC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_payment_delivery(self, delivery_id: str, *, status: str, error: str | None = None) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE payment_delivery_queue
                SET status=?, attempts=attempts+1, last_error=?, sent_at=CASE WHEN ?= 'sent' THEN ? ELSE sent_at END
                WHERE delivery_id=?
                """,
                (status, error, status, _now(), delivery_id),
            )

    def new_quote_id(self) -> str:
        return f"quo_{uuid.uuid4().hex[:16]}"

    def create_quote(self, conn: sqlite3.Connection, row: dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO commercial_quotes (
                quote_id, tenant_id, seller_entity, buyer_email, lines_json,
                notes, status, reference_code, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                row["quote_id"],
                row["tenant_id"],
                row["seller_entity"],
                row["buyer_email"],
                json.dumps(row["lines"]),
                row.get("notes"),
                row["status"],
                row["reference_code"],
                row["created_at"],
                row["updated_at"],
            ),
        )

    def get_quote(self, quote_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM commercial_quotes WHERE quote_id=?", (quote_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["lines"] = json.loads(data["lines_json"])
        return data

    def enqueue_email(
        self,
        conn: sqlite3.Connection,
        *,
        template: str,
        recipient: str,
        payload: dict[str, Any],
    ) -> str:
        message_id = f"msg_{uuid.uuid4().hex[:16]}"
        conn.execute(
            """
            INSERT INTO commerce_email_outbox (
                message_id, template, recipient, payload_json, status, created_at
            ) VALUES (?,?,?,?,?,?)
            """,
            (message_id, template, recipient.lower(), json.dumps(payload), "pending", _now()),
        )
        return message_id

    def list_pending_emails(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT * FROM commerce_email_outbox
            WHERE status='pending' AND attempts < 8
            ORDER BY created_at ASC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item["payload_json"])
            out.append(item)
        return out

    def mark_email_delivery(
        self,
        message_id: str,
        *,
        status: str,
        error: str | None = None,
        provider_message_id: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE commerce_email_outbox
                SET status=?, attempts=attempts+1, last_error=?,
                    provider_message_id=COALESCE(?, provider_message_id),
                    sent_at=CASE WHEN ?= 'sent' THEN ? ELSE sent_at END
                WHERE message_id=?
                """,
                (status, error, provider_message_id, status, _now(), message_id),
            )

    def close(self) -> None:
        self._conn.close()
