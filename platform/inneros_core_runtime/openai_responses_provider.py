"""Qwen-first development assistant with authorized OpenAI Responses API escalation.

Reuses Owner Vault for a single corporate OpenAI API key, executes tools/files locally only,
enforces cumulative USD budget + daily call limits + per-request output token caps,
and logs token/cost/latency usage to SQLite, Mongo, and local JSONL.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
DEFAULT_QWEN_URL = "http://127.0.0.1:18000/v1/chat/completions"
DEFAULT_QWEN_MODEL = "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"
DEFAULT_OPENAI_MODEL = "gpt-4.1-mini"
HARD_MAX_OUTPUT_TOKENS = 2048
DEFAULT_MAX_USD = 5.0
DEFAULT_MAX_CALLS_PER_DAY = 25

# Centralized USD per 1M tokens (input, output). Mini/nano tiers are strictly cheaper than full tiers.
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-5.4-nano": (0.20, 0.80),
    "gpt-5.4-mini": (0.75, 3.00),
    "gpt-5.4": (2.50, 10.00),
    "gpt-5.5": (3.00, 12.00),
    "gpt-6-luna": (2.00, 8.00),
    "gpt-6.1-terra": (2.50, 10.00),
    "gpt-6.2-sol": (3.00, 12.00),
    "gpt-6-astra": (3.50, 14.00),
    "gpt-6.2-astra": (3.50, 14.00),
    "gpt-6.3-astra": (4.00, 16.00),
}

AUTHORIZED_MODELS_CATALOG: list[dict[str, Any]] = [
    {"id": DEFAULT_QWEN_MODEL, "provider": "qwen_amd_local", "tier": "local_first", "default": True},
    {"id": "gpt-4.1-mini", "provider": "openai_responses_api", "tier": "fast_code", "default": False},
    {"id": "gpt-4.1", "provider": "openai_responses_api", "tier": "standard_code", "default": False},
    {"id": "gpt-5.4-mini", "provider": "openai_responses_api", "tier": "modern_fast", "default": False},
    {"id": "gpt-6-luna", "provider": "openai_responses_api", "tier": "modern_design", "default": False},
    {"id": "gpt-6.1-terra", "provider": "openai_responses_api", "tier": "modern_architecture", "default": False},
    {"id": "gpt-6.2-sol", "provider": "openai_responses_api", "tier": "modern_reasoning", "default": False},
    {"id": "gpt-6-astra", "provider": "openai_responses_api", "tier": "modern_flagship", "default": False},
    {"id": "gpt-6.3-astra", "provider": "openai_responses_api", "tier": "modern_flagship", "default": False},
]

_DB_LOCK = threading.Lock()


class MissingOpenAIKeyError(RuntimeError):
    """Raised when OpenAI escalation is requested without a key in Owner Vault or env."""


class BudgetExceededError(RuntimeError):
    """Raised when cumulative USD budget or daily call limit is reached."""


def _normalize_model_for_pricing(model: str) -> str:
    clean = (model or "").strip().lower()
    if clean in _MODEL_PRICING_PER_1M:
        return clean
    # Longest prefix match ensures "gpt-4.1-mini-2025-04-14" matches "gpt-4.1-mini" instead of "gpt-4.1".
    for candidate in sorted(_MODEL_PRICING_PER_1M.keys(), key=len, reverse=True):
        if clean.startswith(candidate):
            return candidate
    return clean


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    norm = _normalize_model_for_pricing(model)
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(norm, (2.00, 8.00))
    cost = (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0
    return round(cost, 8)


def list_authorized_models() -> list[dict[str, Any]]:
    """Return Qwen-first local + authorized OpenAI Responses models (never Codex)."""
    return [dict(item) for item in AUTHORIZED_MODELS_CATALOG if "codex" not in item["id"].lower()]


def _budget_db_path(db_path: Path | None = None) -> Path:
    return db_path or Path(
        os.environ.get(
            "INNEROS_OPENAI_BUDGET_DB",
            "/home/rlopez/inneros/inneros_core/var/openai_responses_budget.db",
        )
    )


def _init_budget_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS openai_usage_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts_utc TEXT NOT NULL,
            day_utc TEXT NOT NULL,
            project TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            response_id TEXT,
            input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            total_tokens INTEGER NOT NULL,
            estimated_cost_usd REAL NOT NULL,
            latency_ms REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'committed'
        )
        """
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(openai_usage_ledger)").fetchall()}
    if "status" not in cols:
        conn.execute("ALTER TABLE openai_usage_ledger ADD COLUMN status TEXT NOT NULL DEFAULT 'committed'")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_mongo_reconcile (
            slot_id TEXT PRIMARY KEY,
            reserved_usd REAL NOT NULL,
            record_json TEXT NOT NULL,
            reconciled INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )


def _queue_pending_reconcile(slot_id: Any, reserved_usd: float, record: dict[str, Any], db_path: Path | None = None) -> None:
    path = _budget_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _DB_LOCK:
        conn = sqlite3.connect(str(path), timeout=15)
        try:
            _init_budget_db(conn)
            conn.execute(
                """
                INSERT OR IGNORE INTO pending_mongo_reconcile (slot_id, reserved_usd, record_json, reconciled, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (str(slot_id), float(reserved_usd), json.dumps(record, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        finally:
            conn.close()


def reconcile_pending_mongo_slots(db_path: Path | None = None) -> dict[str, Any]:
    """Idempotently reconcile any Mongo budget commits that failed mid-inference."""
    state_col, ledger_col = _mongo_budget_handles()
    if state_col is None or ledger_col is None:
        return {"ok": False, "reconciled": 0, "reason": "mongo_unreachable"}
    path = _budget_db_path(db_path)
    if not path.is_file():
        return {"ok": True, "reconciled": 0}
    reconciled_count = 0
    with _DB_LOCK:
        conn = sqlite3.connect(str(path), timeout=15)
        try:
            _init_budget_db(conn)
            rows = conn.execute(
                "SELECT slot_id, reserved_usd, record_json FROM pending_mongo_reconcile WHERE reconciled = 0"
            ).fetchall()
        finally:
            conn.close()

    for slot_id_str, reserved_usd, record_json in rows:
        try:
            from bson import ObjectId
            oid: Any = ObjectId(slot_id_str) if len(slot_id_str) == 24 else slot_id_str
        except Exception:
            oid = slot_id_str
        record = json.loads(record_json)
        usage = record.get("usage") or {}
        actual_usd = float(record.get("estimated_cost_usd", 0.0))
        prev = ledger_col.find_one_and_update(
            {"_id": oid, "balance_applied": {"$ne": True}},
            {
                "$set": {
                    "ts_utc": record["ts_utc"],
                    "project": record.get("project", "living-lab"),
                    "model": record["model"],
                    "response_id": record.get("response_id"),
                    "input_tokens": int(usage.get("input_tokens", 0)),
                    "output_tokens": int(usage.get("output_tokens", 0)),
                    "total_tokens": int(usage.get("total_tokens", 0)),
                    "estimated_cost_usd": actual_usd,
                    "latency_ms": float(record.get("latency_ms", 0.0)),
                    "status": "committed",
                    "reconciled": True,
                }
            },
        )
        if prev is not None:
            delta = round(actual_usd - float(reserved_usd), 8)
            if delta != 0.0:
                state_col.update_one(
                    {"_id": "global_budget", "applied_commit_ids": {"$ne": str(oid)}},
                    {
                        "$inc": {"reserved_plus_committed_usd": delta},
                        "$addToSet": {"applied_commit_ids": str(oid)},
                    },
                )
            ledger_col.update_one({"_id": oid}, {"$set": {"balance_applied": True}})
            reconciled_count += 1
        with _DB_LOCK:
            conn = sqlite3.connect(str(path), timeout=15)
            try:
                conn.execute("UPDATE pending_mongo_reconcile SET reconciled = 1 WHERE slot_id = ?", (slot_id_str,))
                conn.commit()
            finally:
                conn.close()
    return {"ok": True, "reconciled": reconciled_count}


def _estimate_max_reservation_usd(
    model_id: str,
    prompt: str,
    instructions: str,
    max_output_tokens: int,
) -> float:
    est_input_tokens = max(256, (len(prompt or "") + len(instructions or "")) // 2 + 128)
    capped_out = max(16, min(int(max_output_tokens), HARD_MAX_OUTPUT_TOKENS))
    return estimate_cost_usd(model_id, est_input_tokens, capped_out)


def _mongo_budget_handles():
    if os.environ.get("INNEROS_OPENAI_BUDGET_BACKEND", "").strip().lower() == "sqlite":
        return None, None
    try:
        from raphiia_openai import mongo_store
        db = mongo_store.get_db()
        return db["openai_responses_budget_state"], db["openai_responses_budget_ledger"]
    except Exception:
        return None, None


def get_budget_status(db_path: Path | None = None) -> dict[str, Any]:
    max_usd = float(os.environ.get("INNEROS_OPENAI_MAX_USD", str(DEFAULT_MAX_USD)))
    max_calls = int(os.environ.get("INNEROS_OPENAI_MAX_CALLS_PER_DAY", str(DEFAULT_MAX_CALLS_PER_DAY)))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if db_path is None:
        reconcile_pending_mongo_slots()
        state_col, _ = _mongo_budget_handles()
        if state_col is not None:
            try:
                doc = state_col.find_one({"_id": "global_budget"}) or {}
                cum_usd = round(float(doc.get("reserved_plus_committed_usd", 0.0)), 8)
                calls_today = int(doc.get("calls_today", 0)) if doc.get("day_utc") == today else 0
                return {
                    "backend": "mongo_shared",
                    "cumulative_usd": cum_usd,
                    "max_usd": max_usd,
                    "remaining_usd": round(max(0.0, max_usd - cum_usd), 8),
                    "calls_today": calls_today,
                    "max_calls_per_day": max_calls,
                    "remaining_calls_today": max(0, max_calls - calls_today),
                }
            except Exception:
                pass
        # Shared budget unreachable: never expose full global $5/25 budget on offline SQLite!
        max_usd = float(os.environ.get("INNEROS_OPENAI_OFFLINE_SLICE_USD", "0.0"))
        max_calls = int(os.environ.get("INNEROS_OPENAI_OFFLINE_SLICE_CALLS", "0"))
    path = _budget_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _DB_LOCK:
        conn = sqlite3.connect(str(path), timeout=15)
        try:
            _init_budget_db(conn)
            conn.commit()
            cum_usd = float(
                conn.execute(
                    "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM openai_usage_ledger "
                    "WHERE provider = 'openai_responses_api' AND status IN ('reserved', 'committed')"
                ).fetchone()[0]
            )
            calls_today = int(
                conn.execute(
                    "SELECT COUNT(*) FROM openai_usage_ledger "
                    "WHERE provider = 'openai_responses_api' AND day_utc = ? AND status IN ('reserved', 'committed')",
                    (today,),
                ).fetchone()[0]
            )
        finally:
            conn.close()
    return {
        "backend": "sqlite_local",
        "cumulative_usd": round(cum_usd, 8),
        "max_usd": max_usd,
        "remaining_usd": round(max(0.0, max_usd - cum_usd), 8),
        "calls_today": calls_today,
        "max_calls_per_day": max_calls,
        "remaining_calls_today": max(0, max_calls - calls_today),
    }


def _reserve_budget_slot(
    project: str,
    model: str,
    max_reserved_usd: float,
    db_path: Path | None = None,
) -> tuple[str, Any, float]:
    max_usd = float(os.environ.get("INNEROS_OPENAI_MAX_USD", str(DEFAULT_MAX_USD)))
    max_calls = int(os.environ.get("INNEROS_OPENAI_MAX_CALLS_PER_DAY", str(DEFAULT_MAX_CALLS_PER_DAY)))
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    reserve_usd = round(max(0.0, float(max_reserved_usd)), 8)

    # El guard unificado aporta el kill switch global y el tope mensual que este
    # circuito no tenía. Se consulta primero para que apagar el gasto externo
    # desde un solo lugar también detenga las escalaciones a OpenAI.
    try:
        from inneros_core_runtime import paid_api_guard as _pguard

        if _pguard.kill_switch_on():
            raise BudgetExceededError("paid_api_kill_switch_on")
        _paused = _pguard.is_paused("openai")
        if _paused.get("paused"):
            raise BudgetExceededError(f"openai_paused_until:{_paused.get('pause_until')}")
    except BudgetExceededError:
        raise
    except Exception:
        pass

    if db_path is None:
        reconcile_pending_mongo_slots()
        state_col, ledger_col = _mongo_budget_handles()
        if state_col is not None and ledger_col is not None:
            try:
                from pymongo import ReturnDocument

                state_col.update_one(
                    {"_id": "global_budget"},
                    {"$setOnInsert": {"reserved_plus_committed_usd": 0.0, "day_utc": today, "calls_today": 0}},
                    upsert=True,
                )
                state_col.update_one(
                    {"_id": "global_budget", "day_utc": {"$ne": today}},
                    {"$set": {"day_utc": today, "calls_today": 0}},
                )
                max_allowed_before = round(max_usd - reserve_usd, 8)
                updated = state_col.find_one_and_update(
                    {
                        "_id": "global_budget",
                        "day_utc": today,
                        "calls_today": {"$lt": max_calls},
                        "reserved_plus_committed_usd": {"$lte": max_allowed_before},
                    },
                    {"$inc": {"calls_today": 1, "reserved_plus_committed_usd": reserve_usd}},
                    return_document=ReturnDocument.AFTER,
                )
                if updated is None:
                    cur_state = state_col.find_one({"_id": "global_budget"}) or {}
                    cur_usd = float(cur_state.get("reserved_plus_committed_usd", 0.0))
                    cur_calls = int(cur_state.get("calls_today", 0))
                    if cur_calls >= max_calls:
                        raise BudgetExceededError(f"OpenAI shared daily call limit reached ({cur_calls} >= {max_calls})")
                    raise BudgetExceededError(
                        f"OpenAI shared cumulative budget exhausted ({cur_usd:.6f} + {reserve_usd:.6f} > {max_usd:.2f} USD)"
                    )
                ins = ledger_col.insert_one(
                    {
                        "ts_utc": now.isoformat(),
                        "day_utc": today,
                        "project": project,
                        "provider": "openai_responses_api",
                        "model": model,
                        "estimated_cost_usd": reserve_usd,
                        "status": "reserved",
                    }
                )
                return "mongo", ins.inserted_id, reserve_usd
            except BudgetExceededError:
                raise
            except Exception:
                pass
        # Shared Mongo budget unreachable: enforce pre-allocated offline slice only (default 0 -> fail closed to local Qwen).
        max_usd = float(os.environ.get("INNEROS_OPENAI_OFFLINE_SLICE_USD", "0.0"))
        max_calls = int(os.environ.get("INNEROS_OPENAI_OFFLINE_SLICE_CALLS", "0"))
        if max_usd <= 0.0 or max_calls <= 0:
            raise BudgetExceededError(
                "Shared Mongo budget unreachable and no offline slice allocated; continue with local Qwen AMD."
            )

    path = _budget_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _DB_LOCK:
        conn = sqlite3.connect(str(path), timeout=15, isolation_level=None)
        try:
            _init_budget_db(conn)
            conn.execute("BEGIN IMMEDIATE")
            cum_usd = float(
                conn.execute(
                    "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM openai_usage_ledger "
                    "WHERE provider = 'openai_responses_api' AND status IN ('reserved', 'committed')"
                ).fetchone()[0]
            )
            calls_today = int(
                conn.execute(
                    "SELECT COUNT(*) FROM openai_usage_ledger "
                    "WHERE provider = 'openai_responses_api' AND day_utc = ? AND status IN ('reserved', 'committed')",
                    (today,),
                ).fetchone()[0]
            )
            if cum_usd + reserve_usd > max_usd:
                conn.execute("ROLLBACK")
                raise BudgetExceededError(
                    f"OpenAI cumulative budget exhausted ({cum_usd:.6f} + {reserve_usd:.6f} > {max_usd:.2f} USD)"
                )
            if calls_today >= max_calls:
                conn.execute("ROLLBACK")
                raise BudgetExceededError(
                    f"OpenAI daily call limit reached ({calls_today} >= {max_calls})"
                )
            cur = conn.execute(
                """
                INSERT INTO openai_usage_ledger (
                    ts_utc, day_utc, project, provider, model, response_id,
                    input_tokens, output_tokens, total_tokens, estimated_cost_usd, latency_ms, status
                ) VALUES (?, ?, ?, 'openai_responses_api', ?, NULL, 0, 0, 0, ?, 0.0, 'reserved')
                """,
                (now.isoformat(), today, project, model, reserve_usd),
            )
            row_id = int(cur.lastrowid)
            conn.execute("COMMIT")
            return "sqlite", row_id, reserve_usd
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()


def _commit_budget_slot(
    slot_ref: tuple[str, Any, float],
    record: dict[str, Any],
    db_path: Path | None = None,
) -> None:
    backend, row_id, reserved_usd = slot_ref
    usage = record.get("usage") or {}
    actual_usd = float(record.get("estimated_cost_usd", 0.0))
    if backend == "mongo":
        state_col, ledger_col = _mongo_budget_handles()
        if state_col is not None and ledger_col is not None:
            try:
                prev = ledger_col.find_one_and_update(
                    {"_id": row_id, "balance_applied": {"$ne": True}},
                    {
                        "$set": {
                            "ts_utc": record["ts_utc"],
                            "project": record.get("project", "living-lab"),
                            "model": record["model"],
                            "response_id": record.get("response_id"),
                            "input_tokens": int(usage.get("input_tokens", 0)),
                            "output_tokens": int(usage.get("output_tokens", 0)),
                            "total_tokens": int(usage.get("total_tokens", 0)),
                            "estimated_cost_usd": actual_usd,
                            "latency_ms": float(record.get("latency_ms", 0.0)),
                            "status": "committed",
                        }
                    },
                )
                if prev is not None:
                    delta = round(actual_usd - reserved_usd, 8)
                    if delta != 0.0:
                        state_col.update_one(
                            {"_id": "global_budget", "applied_commit_ids": {"$ne": str(row_id)}},
                            {
                                "$inc": {"reserved_plus_committed_usd": delta},
                                "$addToSet": {"applied_commit_ids": str(row_id)},
                            },
                        )
                    ledger_col.update_one({"_id": row_id}, {"$set": {"balance_applied": True}})
                return
            except Exception:
                pass
        _queue_pending_reconcile(row_id, reserved_usd, record, db_path)
        return

    path = _budget_db_path(db_path)
    with _DB_LOCK:
        conn = sqlite3.connect(str(path), timeout=15)
        try:
            conn.execute(
                """
                UPDATE openai_usage_ledger
                SET ts_utc = ?, project = ?, model = ?, response_id = ?,
                    input_tokens = ?, output_tokens = ?, total_tokens = ?,
                    estimated_cost_usd = ?, latency_ms = ?, status = 'committed'
                WHERE id = ?
                """,
                (
                    record["ts_utc"],
                    record.get("project", "living-lab"),
                    record["model"],
                    record.get("response_id"),
                    int(usage.get("input_tokens", 0)),
                    int(usage.get("output_tokens", 0)),
                    int(usage.get("total_tokens", 0)),
                    actual_usd,
                    float(record.get("latency_ms", 0.0)),
                    row_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()


def _release_budget_slot(slot_ref: tuple[str, Any, float], db_path: Path | None = None) -> None:
    backend, row_id, reserved_usd = slot_ref
    if backend == "mongo":
        state_col, ledger_col = _mongo_budget_handles()
        if state_col is not None and ledger_col is not None:
            state_col.update_one(
                {"_id": "global_budget"},
                {"$inc": {"calls_today": -1, "reserved_plus_committed_usd": -reserved_usd}},
            )
            ledger_col.delete_one({"_id": row_id, "status": "reserved"})
            return

    path = _budget_db_path(db_path)
    with _DB_LOCK:
        conn = sqlite3.connect(str(path), timeout=15)
        try:
            conn.execute("DELETE FROM openai_usage_ledger WHERE id = ? AND status = 'reserved'", (row_id,))
            conn.commit()
        finally:
            conn.close()


def resolve_openai_api_key() -> str:
    """Resolve single corporate OpenAI API key from Owner Vault first, then env."""
    try:
        from inneros_core_runtime import owner_vault

        for cat, key in (("openai", "api_key"), ("model_api_provider", "openai_api_key")):
            try:
                cred = owner_vault.get_owner_credential(key, category=cat, reveal=True)
                val = (cred.get("value") or cred.get("secret") or "").strip()
                if val:
                    return val
            except Exception:
                continue
    except Exception:
        pass
    return os.environ.get("OPENAI_API_KEY", "").strip()


def _log_usage(
    record: dict[str, Any],
    *,
    log_path: Path | None = None,
    budget_db_path: Path | None = None,
    skip_sqlite: bool = False,
) -> None:
    # 1. SQLite budget ledger
    if not skip_sqlite:
        db_file = _budget_db_path(budget_db_path)
    if not skip_sqlite:
        try:
            db_file.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(db_file), timeout=15)
            try:
                _init_budget_db(conn)
                usage = record.get("usage") or {}
                conn.execute(
                    """
                    INSERT INTO openai_usage_ledger (
                        ts_utc, day_utc, project, provider, model, response_id,
                        input_tokens, output_tokens, total_tokens, estimated_cost_usd, latency_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record["ts_utc"],
                        record["ts_utc"][:10],
                        record.get("project", "living-lab"),
                        record["provider"],
                        record["model"],
                        record.get("response_id"),
                        int(usage.get("input_tokens", 0)),
                        int(usage.get("output_tokens", 0)),
                        int(usage.get("total_tokens", 0)),
                        float(record.get("estimated_cost_usd", 0.0)),
                        float(record.get("latency_ms", 0.0)),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except OSError:
            pass

    # 2. Local JSONL audit log
    target = log_path or Path(
        os.environ.get(
            "INNEROS_OPENAI_USAGE_LOG",
            "/home/rlopez/inneros/inneros_core/var/openai_responses_usage.jsonl",
        )
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass

    # 3. Mongo routing log (best-effort)
    try:
        from raphiia_openai import mongo_store
        from raphiia_openai.settings import COL_AI_ROUTING_LOG

        db = mongo_store.get_db()
        db[COL_AI_ROUTING_LOG].insert_one(dict(record))
    except Exception:
        pass


def call_qwen_local(
    prompt: str,
    *,
    system_prompt: str = "You are a concise, precise software engineer.",
    max_tokens: int = 256,
    qwen_url: str | None = None,
    model: str | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    urls = (
        [qwen_url.strip()]
        if qwen_url
        else (
            [os.environ["INNEROS_QWEN_URL"].strip()]
            if os.environ.get("INNEROS_QWEN_URL")
            else [DEFAULT_QWEN_URL, "http://127.0.0.1:8000/v1/chat/completions"]
        )
    )
    model_id = (model or os.environ.get("INNEROS_QWEN_MODEL", DEFAULT_QWEN_MODEL)).strip()
    capped = max(16, min(int(max_tokens), HARD_MAX_OUTPUT_TOKENS))
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": capped,
    }
    t0 = time.monotonic()
    last_exc: Exception | None = None
    data = None
    for url in urls:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except Exception as exc:
            last_exc = exc
    if data is None:
        raise last_exc or RuntimeError("Qwen local unavailable")
    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    text = data["choices"][0]["message"]["content"]
    usage = data.get("usage") or {}
    return {
        "ok": True,
        "provider": "qwen_amd_local",
        "model": model_id,
        "text": text,
        "usage": {
            "input_tokens": int(usage.get("prompt_tokens", 0)),
            "output_tokens": int(usage.get("completion_tokens", 0)),
            "total_tokens": int(usage.get("total_tokens", 0)),
        },
        "latency_ms": latency_ms,
        "estimated_cost_usd": 0.0,
    }


def _extract_responses_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"]:
        return data["output_text"]
    parts: list[str] = []
    for item in data.get("output") or []:
        for content in item.get("content") or []:
            if content.get("type") in ("output_text", "text") and content.get("text"):
                parts.append(str(content["text"]))
    return "\n".join(parts)


def call_openai_responses(
    prompt: str,
    *,
    instructions: str = "You are a concise, precise software engineer. Output code only when asked.",
    max_output_tokens: int = 256,
    model: str | None = None,
    api_key: str | None = None,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    budget_db_path: Path | None = None,
    project: str = "living-lab",
    timeout: int = 30,
) -> dict[str, Any]:
    model_id = (model or os.environ.get("INNEROS_OPENAI_MODEL", DEFAULT_OPENAI_MODEL)).strip()
    if "codex" in model_id.lower():
        raise ValueError("Codex models are disabled by organization policy.")
    key = (api_key or resolve_openai_api_key()).strip()
    if not key:
        raise MissingOpenAIKeyError(
            "OpenAI API key not found in Owner Vault (category='openai', key='api_key') or OPENAI_API_KEY env."
        )
    max_reserved_usd = _estimate_max_reservation_usd(model_id, prompt, instructions, max_output_tokens)
    slot_ref = _reserve_budget_slot(project, model_id, max_reserved_usd, budget_db_path)
    capped = max(16, min(int(max_output_tokens), HARD_MAX_OUTPUT_TOKENS))
    payload = {
        "model": model_id,
        "instructions": instructions,
        "input": prompt,
        "max_output_tokens": capped,
        "store": False,
    }
    req = urllib.request.Request(
        OPENAI_RESPONSES_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    t0 = time.monotonic()
    try:
        if transport is not None:
            data = transport(req, timeout)
        else:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        _release_budget_slot(slot_ref, budget_db_path)
        raise
    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    usage = data.get("usage") or {}
    in_tok = int(usage.get("input_tokens", 0))
    out_tok = int(usage.get("output_tokens", 0))
    tot_tok = int(usage.get("total_tokens", in_tok + out_tok))
    used_model = str(data.get("model") or model_id)
    cost_usd = estimate_cost_usd(used_model, in_tok, out_tok)
    res = {
        "ok": True,
        "provider": "openai_responses_api",
        "response_id": data.get("id"),
        "model": used_model,
        "text": _extract_responses_text(data),
        "usage": {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "total_tokens": tot_tok,
        },
        "latency_ms": latency_ms,
        "estimated_cost_usd": cost_usd,
        "reserved_max_usd": max_reserved_usd,
    }
    _commit_budget_slot(
        slot_ref,
        {
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "project": project,
            "provider": res["provider"],
            "response_id": res.get("response_id"),
            "model": res["model"],
            "usage": res["usage"],
            "estimated_cost_usd": cost_usd,
            "latency_ms": latency_ms,
        },
        budget_db_path,
    )
    return res


def assist_dev(
    prompt: str,
    *,
    project: str = "living-lab",
    escalate: bool = False,
    allow_openai_fallback: bool = False,
    max_output_tokens: int = 256,
    openai_model: str | None = None,
    transport: Callable[[urllib.request.Request, int], dict[str, Any]] | None = None,
    usage_log_path: Path | None = None,
    budget_db_path: Path | None = None,
) -> dict[str, Any]:
    """Local-first Qwen AMD dev assistant with budget-guarded OpenAI Responses API escalation."""
    if not escalate:
        try:
            res = call_qwen_local(prompt, max_tokens=max_output_tokens)
            _log_usage(
                {
                    "ts_utc": datetime.now(timezone.utc).isoformat(),
                    "project": project,
                    "provider": res["provider"],
                    "model": res["model"],
                    "usage": res["usage"],
                    "estimated_cost_usd": 0.0,
                    "latency_ms": res["latency_ms"],
                    "escalated": False,
                },
                log_path=usage_log_path,
                budget_db_path=budget_db_path,
            )
            return res
        except Exception as exc:
            if not allow_openai_fallback:
                raise RuntimeError(f"Qwen local failed and OpenAI escalation not authorized: {exc}") from exc

    res = call_openai_responses(
        prompt,
        max_output_tokens=max_output_tokens,
        model=openai_model,
        transport=transport,
        budget_db_path=budget_db_path,
        project=project,
    )
    res.pop("_reserved_slot_id", None)
    # Audit log to JSONL + Mongo (SQLite budget row already committed atomically).
    _log_usage(
        {
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "project": project,
            "provider": res["provider"],
            "response_id": res.get("response_id"),
            "model": res["model"],
            "usage": res["usage"],
            "estimated_cost_usd": res["estimated_cost_usd"],
            "latency_ms": res["latency_ms"],
            "escalated": True,
        },
        log_path=usage_log_path,
        skip_sqlite=True,
    )
    return res
