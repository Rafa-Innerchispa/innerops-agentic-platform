"""Persistent Commerce worker: durable inquiry notices + buyer/owner email outbox.

Runs both queues in one process so the existing SMTP notice configuration and
SMTP2GO_API_KEY are served by a single supervised writer. Logs aggregate counts
only; never logs recipients, message bodies, credentials or SMTP provider IDs.
"""
from __future__ import annotations

import json
import os
import signal
import threading
from typing import Any

from inneros_commerce.email_worker import process_commerce_email_batch
from inneros_commerce.inquiry_notices import process_batch as process_inquiry_batch
from inneros_commerce.store import CommerceStore


def _write_allowed() -> bool:
    return (
        os.environ.get("INNEROS_COMMERCE_ROLE", "primary").strip().lower()
        != "backup_readonly"
        and os.environ.get("INNEROS_COMMERCE_WRITE_ENABLED", "true").lower()
        in ("true", "1", "yes", "on")
    )


def run_once(
    store: CommerceStore,
    *,
    inquiry_limit: int = 10,
    email_limit: int = 25,
    inquiry_processor: Any = None,
    email_processor: Any = None,
) -> dict[str, Any]:
    """Drain a bounded batch from both queues; safe to call repeatedly."""
    inquiry_fn = inquiry_processor or process_inquiry_batch
    email_fn = email_processor or process_commerce_email_batch
    inquiry = inquiry_fn(store, limit=inquiry_limit)
    email = (
        email_fn(store, limit=email_limit)
        if _write_allowed()
        else {"ok": False, "skipped": "readonly_or_write_disabled"}
    )
    return {"ok": True, "inquiry": inquiry, "email": email}


def main() -> None:
    done = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    signal.signal(signal.SIGINT, lambda *_: done.set())
    interval = max(
        1.0,
        min(60.0, float(os.environ.get("INNEROS_COMMERCE_WORKER_INTERVAL_SECONDS", "10"))),
    )
    store = CommerceStore(os.environ["INNEROS_COMMERCE_DB_PATH"])
    while not done.is_set():
        try:
            result = run_once(store)
            print(json.dumps(result, separators=(",", ":")), flush=True)
        except Exception:
            print(
                json.dumps({"ok": False, "error": "commerce_mail_worker_failed"}),
                flush=True,
            )
        done.wait(interval)


if __name__ == "__main__":
    main()
