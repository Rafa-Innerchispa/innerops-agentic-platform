"""Guard de gasto para APIs de inferencia pagas por uso (pay-as-you-go).

Las CLI (Cursor/Codex/Antigravity) ya tenían tope en
`external_repair_agent._credit_config()` y en `execution_resource_guard`.
Las APIs por token —Nebius, OpenAI Responses, DeepSeek, Anthropic, Fireworks—
quedaban fuera: un agente podía llamarlas en bucle sin límite y solo te
enterabas en la factura de la tarjeta.

Este módulo es el punto único de admisión antes de gastar en cualquiera de
esas APIs. Es fail-closed: si no hay presupuesto configurado para el
proveedor, no se gasta. Registra cada llamada con su costo estimado en Mongo
para que el tope sea acumulativo y auditable, no una promesa en el prompt.

Diseño:
- Presupuesto por proveedor: diario (USD) y mensual (USD), más un tope de
  llamadas por día.
- Reserva atómica antes de la llamada (evita que dos agentes pasen a la vez
  el mismo saldo), con confirmación posterior del costo real.
- `INNEROS_PAID_API_GLOBAL_KILL_SWITCH=1` bloquea todo gasto externo al
  instante sin tocar código ni reiniciar nada más que el proceso llamador.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from raphiia_openai import mongo_store

STATE = "paid_api_budget_state"
LEDGER = "paid_api_budget_ledger"

# Presupuestos por defecto, en USD. Deliberadamente bajos: el objetivo es que
# un bucle descontrolado cueste centavos, no la tarjeta. Se suben por env o
# por configuración en Mongo cuando haya una razón concreta.
DEFAULT_DAILY_USD: dict[str, float] = {
    "nebius": 2.0,
    "openai": 5.0,
    "deepseek": 1.0,
    "anthropic": 2.0,
    "fireworks": 2.0,
    "aimlapi": 1.0,
    "openrouter": 2.0,
    "assemblyai": 1.0,
    "brightdata": 2.0,
}
DEFAULT_MONTHLY_USD: dict[str, float] = {
    "nebius": 20.0,
    "openai": 50.0,
    "deepseek": 10.0,
    "anthropic": 20.0,
    "fireworks": 20.0,
    "aimlapi": 10.0,
    "openrouter": 20.0,
    "assemblyai": 10.0,
    "brightdata": 20.0,
}
DEFAULT_DAILY_CALLS: dict[str, int] = {
    "nebius": 40,
    "openai": 25,
    "deepseek": 50,
    "anthropic": 30,
    "fireworks": 50,
    "aimlapi": 40,
    "openrouter": 50,
    "assemblyai": 30,
    "brightdata": 60,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _provider(provider: str) -> str:
    return (provider or "").strip().lower().replace("_", "-")


def kill_switch_on() -> bool:
    return str(os.getenv("INNEROS_PAID_API_GLOBAL_KILL_SWITCH", "")).strip().lower() in {"1", "true", "yes", "on"}


def _limits(provider: str) -> dict[str, Any]:
    """Límites efectivos: env > Mongo > default. Cero significa 'no permitido'."""
    p = _provider(provider)
    env_key = p.upper().replace("-", "_")
    daily = os.getenv(f"INNEROS_PAID_DAILY_USD_{env_key}")
    monthly = os.getenv(f"INNEROS_PAID_MONTHLY_USD_{env_key}")
    calls = os.getenv(f"INNEROS_PAID_DAILY_CALLS_{env_key}")
    try:
        daily_usd = float(daily) if daily not in (None, "") else DEFAULT_DAILY_USD.get(p, 0.0)
    except ValueError:
        daily_usd = 0.0
    try:
        monthly_usd = float(monthly) if monthly not in (None, "") else DEFAULT_MONTHLY_USD.get(p, 0.0)
    except ValueError:
        monthly_usd = 0.0
    try:
        daily_calls = int(calls) if calls not in (None, "") else DEFAULT_DAILY_CALLS.get(p, 0)
    except ValueError:
        daily_calls = 0
    return {"daily_usd": daily_usd, "monthly_usd": monthly_usd, "daily_calls": daily_calls}


def budget_status(provider: str = "") -> dict[str, Any]:
    """Cuánto se ha gastado y cuánto queda, por proveedor."""
    db = mongo_store.get_db()
    now = _now()
    day = now.strftime("%Y-%m-%d")
    month = now.strftime("%Y-%m")
    providers = [_provider(provider)] if provider else sorted(DEFAULT_DAILY_USD)
    rows: list[dict[str, Any]] = []
    for p in providers:
        lim = _limits(p)
        d = db[STATE].find_one({"_id": f"paid:{p}:day:{day}"}) or {}
        m = db[STATE].find_one({"_id": f"paid:{p}:month:{month}"}) or {}
        spent_day = float((d.get("state") or {}).get("spent_usd") or 0.0)
        calls_day = int((d.get("state") or {}).get("calls") or 0)
        spent_month = float((m.get("state") or {}).get("spent_usd") or 0.0)
        rows.append(
            {
                "provider": p,
                "spent_today_usd": round(spent_day, 4),
                "daily_limit_usd": lim["daily_usd"],
                "remaining_today_usd": round(max(0.0, lim["daily_usd"] - spent_day), 4),
                "calls_today": calls_day,
                "daily_call_limit": lim["daily_calls"],
                "remaining_calls_today": max(0, lim["daily_calls"] - calls_day),
                "spent_month_usd": round(spent_month, 4),
                "monthly_limit_usd": lim["monthly_usd"],
                "remaining_month_usd": round(max(0.0, lim["monthly_usd"] - spent_month), 4),
                "allowed": lim["daily_usd"] > 0 and lim["monthly_usd"] > 0 and lim["daily_calls"] > 0,
            }
        )
    return {
        "ok": True,
        "kill_switch": kill_switch_on(),
        "external_spend_default": False,
        "providers": rows,
        "advice": (
            "Un proveedor con daily_limit_usd=0 no puede gastar: configure "
            "INNEROS_PAID_DAILY_USD_<PROVEEDOR> para habilitarlo."
        ),
    }


def _state_id(provider: str, period: str) -> str:
    stamp = _now().strftime("%Y-%m-%d") if period == "day" else _now().strftime("%Y-%m")
    return f"paid:{_provider(provider)}:{period}:{stamp}"


def reserve(provider: str, estimated_usd: float, *, task_id: str = "", purpose: str = "") -> dict[str, Any]:
    """Aparta presupuesto antes de una llamada paga. Fail-closed.

    Devuelve `{"ok": True, "reservation": {...}}` o `{"ok": False, "error": ...}`
    con una razón que el llamador debe propagar en vez de llamar igual.
    """
    p = _provider(provider)
    if kill_switch_on():
        return {"ok": False, "error": "paid_api_kill_switch_on", "provider": p}
    lim = _limits(p)
    if lim["daily_usd"] <= 0 or lim["monthly_usd"] <= 0 or lim["daily_calls"] <= 0:
        return {
            "ok": False,
            "error": "paid_provider_not_budgeted",
            "provider": p,
            "detail": "sin presupuesto configurado; el gasto externo está deshabilitado por defecto",
        }

    est = max(0.0, float(estimated_usd or 0.0))
    db = mongo_store.get_db()
    day_id = _state_id(p, "day")
    month_id = _state_id(p, "month")

    db[STATE].update_one(
        {"_id": day_id},
        {"$setOnInsert": {"key": day_id, "provider": p, "period": "day", "state": {"spent_usd": 0.0, "calls": 0}}},
        upsert=True,
    )
    db[STATE].update_one(
        {"_id": month_id},
        {"$setOnInsert": {"key": month_id, "provider": p, "period": "month", "state": {"spent_usd": 0.0, "calls": 0}}},
        upsert=True,
    )

    # Reserva atómica del día: saldo y llamadas en una sola condición.
    day_doc = db[STATE].find_one_and_update(
        {
            "_id": day_id,
            "state.spent_usd": {"$lte": round(lim["daily_usd"] - est, 6)},
            "state.calls": {"$lt": lim["daily_calls"]},
        },
        {"$inc": {"state.spent_usd": est, "state.calls": 1}},
        return_document=True,
    )
    if not day_doc:
        cur = db[STATE].find_one({"_id": day_id}) or {}
        st = cur.get("state") or {}
        return {
            "ok": False,
            "error": "paid_daily_budget_exhausted",
            "provider": p,
            "spent_today_usd": round(float(st.get("spent_usd") or 0.0), 4),
            "daily_limit_usd": lim["daily_usd"],
            "calls_today": int(st.get("calls") or 0),
            "daily_call_limit": lim["daily_calls"],
        }

    month_doc = db[STATE].find_one_and_update(
        {"_id": month_id, "state.spent_usd": {"$lte": round(lim["monthly_usd"] - est, 6)}},
        {"$inc": {"state.spent_usd": est}},
        return_document=True,
    )
    if not month_doc:
        # Revertir la reserva del día: la llamada no va a ocurrir.
        db[STATE].update_one({"_id": day_id}, {"$inc": {"state.spent_usd": -est, "state.calls": -1}})
        cur = db[STATE].find_one({"_id": month_id}) or {}
        return {
            "ok": False,
            "error": "paid_monthly_budget_exhausted",
            "provider": p,
            "spent_month_usd": round(float((cur.get("state") or {}).get("spent_usd") or 0.0), 4),
            "monthly_limit_usd": lim["monthly_usd"],
        }

    reservation = {
        "provider": p,
        "estimated_usd": est,
        "task_id": task_id,
        "purpose": purpose[:200],
        "day_state_id": day_id,
        "month_state_id": month_id,
        "at": _now().isoformat(),
    }
    return {"ok": True, "reservation": reservation}


def settle(reservation: dict[str, Any], actual_usd: float | None = None, *, ok: bool = True, error: str = "") -> dict[str, Any]:
    """Ajusta la reserva al costo real y deja el registro de auditoría."""
    if not isinstance(reservation, dict) or not reservation.get("day_state_id"):
        return {"ok": False, "error": "invalid_reservation"}
    db = mongo_store.get_db()
    est = float(reservation.get("estimated_usd") or 0.0)
    real = est if actual_usd is None else max(0.0, float(actual_usd))
    delta = real - est
    if abs(delta) > 1e-9:
        db[STATE].update_one({"_id": reservation["day_state_id"]}, {"$inc": {"state.spent_usd": delta}})
        db[STATE].update_one({"_id": reservation["month_state_id"]}, {"$inc": {"state.spent_usd": delta}})
    db[LEDGER].insert_one(
        {
            "at": _now().isoformat(),
            "provider": reservation.get("provider"),
            "task_id": reservation.get("task_id"),
            "purpose": reservation.get("purpose"),
            "estimated_usd": est,
            "actual_usd": real,
            "ok": bool(ok),
            "error": error[:200],
        }
    )
    return {"ok": True, "charged_usd": round(real, 6)}


def preflight(provider: str, estimated_usd: float, *, task_id: str = "", purpose: str = "") -> dict[str, Any]:
    """Alias legible para llamadores que solo quieren saber si pueden gastar."""
    return reserve(provider, estimated_usd, task_id=task_id, purpose=purpose)


def pause_provider(provider: str, *, minutes: int = 60, reason: str = "") -> dict[str, Any]:
    """Pausa temporal de un proveedor (p. ej. tras un fallo repetido)."""
    p = _provider(provider)
    until = (_now() + timedelta(minutes=max(1, int(minutes)))).isoformat()
    db = mongo_store.get_db()
    db[STATE].update_one(
        {"_id": f"paid:{p}:pause"},
        {"$set": {"provider": p, "pause_until": until, "reason": reason[:300], "updated_at": _now().isoformat()}},
        upsert=True,
    )
    return {"ok": True, "provider": p, "pause_until": until}


def is_paused(provider: str) -> dict[str, Any]:
    db = mongo_store.get_db()
    doc = db[STATE].find_one({"_id": f"paid:{_provider(provider)}:pause"}) or {}
    until = str(doc.get("pause_until") or "")
    if not until:
        return {"paused": False}
    try:
        when = datetime.fromisoformat(until)
    except ValueError:
        return {"paused": False}
    if when <= _now():
        return {"paused": False}
    return {"paused": True, "pause_until": until, "reason": doc.get("reason")}
