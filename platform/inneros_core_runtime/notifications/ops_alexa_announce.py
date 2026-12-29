"""Alexa (Echo) announce mirror with durable serial queue.

Phone/ntfy can fan out in parallel. Alexa speech cannot: concurrent
notify.send_message calls overlap and drop. Every announce is stored in
Mongo (`ralfia_alexa_announce_queue`) and spoken one-by-one by drain_queue.
"""
from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any

DEFAULT_ECHO = "notify.echo_cuarto_speak"
QUEUE_COL = "ralfia_alexa_announce_queue"
LOCK_COL = "ralfia_alexa_announce_lock"
INTERNAL_ID_RE = re.compile(r"\b(?:ops|msg)_[a-z0-9]+\b", re.IGNORECASE)

EVENT_SPOKEN_ES = {
    "auth_request": "pendiente de autorización",
    "authorized": "tarea aprobada",
    "authorized_pending_claim": "tarea aprobada, esperando al agente",
    "authorized_pending_peer": "tarea aprobada, esperando el otro servidor",
    "claimed": "fue tomada por el agente",
    "in_progress": "está en ejecución",
    "running": "está en ejecución",
    "completed": "tarea finalizada",
    "failed": "tarea fallida",
    "failed_pipeline": "falló en el pipeline",
    "blocked": "quedó bloqueada",
    "blocked_owner_action": "espera una acción tuya",
    "cancelled": "fue cancelada",
    "stalled": "está atascada, sin avance",
    "verification": "está en verificación",
    "created": "acaba de crearse",
    "owner_authorized": "tarea aprobada",
    "awaiting_cursor_claim": "espera que Cursor la tome",
    "awaiting_codex_claim": "espera que Codex la tome",
    "awaiting_antigravity_claim": "espera que Anti Gravity la tome",
    "awaiting_gemini_claim": "espera que Gemini la tome",
    "awaiting_meta_claim": "espera que Meta o Muse la tome",
}

EVENT_SPOKEN_EN = {
    "auth_request": "needs your authorization",
    "authorized": "was authorized",
    "authorized_pending_claim": "is authorized, waiting for the agent",
    "authorized_pending_peer": "is authorized, waiting for the peer server",
    "claimed": "was claimed by the agent",
    "in_progress": "is running",
    "running": "is running",
    "completed": "completed successfully",
    "failed": "failed",
    "failed_pipeline": "failed in the pipeline",
    "blocked": "is blocked",
    "blocked_owner_action": "needs your action",
    "cancelled": "was cancelled",
    "stalled": "is stalled with no progress",
    "verification": "is in verification",
    "created": "was just created",
    "owner_authorized": "was authorized",
    "awaiting_cursor_claim": "is waiting for Cursor to claim it",
    "awaiting_codex_claim": "is waiting for Codex to claim it",
    "awaiting_antigravity_claim": "is waiting for Anti Gravity to claim it",
    "awaiting_gemini_claim": "is waiting for Gemini to claim it",
    "awaiting_meta_claim": "is waiting for Meta or Muse to claim it",
}

# Higher = sooner. Auth/failures before routine completed noise.
EVENT_PRIORITY = {
    "auth_request": 100,
    "blocked_owner_action": 95,
    "failed": 90,
    "failed_pipeline": 90,
    "blocked": 85,
    "stalled": 80,
    "claimed": 50,
    "in_progress": 45,
    "running": 45,
    "authorized": 40,
    "awaiting_cursor_claim": 35,
    "awaiting_codex_claim": 35,
    "awaiting_antigravity_claim": 35,
    "awaiting_gemini_claim": 35,
    "awaiting_meta_claim": 35,
    "verification": 30,
    "completed": 20,
    "cancelled": 10,
}


def speech_english() -> bool:
    return os.getenv("INNEROS_ALEXA_SPEECH_LANGUAGE", "es").strip().lower().startswith("en")


def lifecycle_events_for_alexa() -> frozenset[str]:
    raw = os.getenv(
        "INNEROS_ALEXA_LIFECYCLE_EVENTS",
        ",".join(
            (
                "auth_request",
                "authorized",
                "owner_authorized",
                "authorized_pending_claim",
                "claimed",
                "in_progress",
                "running",
                "verification",
                "completed",
                "failed",
                "failed_pipeline",
                "blocked",
                "blocked_owner_action",
                "stalled",
                "cancelled",
                "awaiting_cursor_claim",
                "awaiting_codex_claim",
                "awaiting_antigravity_claim",
                "awaiting_meta_claim",
            )
        ),
    )
    return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())


def should_announce_lifecycle_event(event: str) -> bool:
    return (event or "").strip().lower() in lifecycle_events_for_alexa()


def mirror_lifecycle_to_alexa(
    task: dict[str, Any],
    *,
    event: str,
    detail: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Hook desde ntfy lifecycle / owner push."""
    if not enabled():
        return {"ok": False, "skipped": "alexa_announce_off"}
    if not force and not should_announce_lifecycle_event(event):
        return {"ok": False, "skipped": "alexa_event_muted", "event": event}
    return announce_ops_event(task, event=event, detail=detail, force=force)


def event_spoken_label(event: str) -> str:
    table = EVENT_SPOKEN_EN if speech_english() else EVENT_SPOKEN_ES
    ev = (event or "").strip().lower()
    if speech_english():
        return table.get(ev, "has an update")
    return table.get(ev, "tiene una actualización")


def enabled() -> bool:
    return os.getenv("NOTIFY_OPS_ALEXA_ANNOUNCE", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def echo_entity() -> str:
    return (
        os.getenv("INNEROS_ALEXA_ECHO_ENTITY")
        or os.getenv("RALFIA_COMPETITION_ECHO")
        or DEFAULT_ECHO
    ).strip() or DEFAULT_ECHO


def _chars_per_sec() -> float:
    try:
        return max(8.0, float(os.getenv("INNEROS_ALEXA_CHARS_PER_SEC", "11")))
    except ValueError:
        return 11.0


def _gap_sec() -> float:
    try:
        return max(0.5, float(os.getenv("INNEROS_ALEXA_QUEUE_GAP_SEC", "1.8")))
    except ValueError:
        return 1.8


def estimate_speak_seconds(phrase: str) -> float:
    """Conservative TTS duration so the next item waits until Echo finishes."""
    n = max(1, len((phrase or "").strip()))
    return (n / _chars_per_sec()) + _gap_sec()


def _speech_clean(text: str, *, strip_internal_ids: bool = False) -> str:
    cleaned = str(text or "")
    if strip_internal_ids:
        cleaned = INTERNAL_ID_RE.sub("", cleaned)
    cleaned = re.sub(r"[*_`#>\-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _title_for_speech(task: dict[str, Any]) -> str:
    title = str(task.get("title") or "").strip()
    title = re.sub(r"^\[matrix[^\]]*\]\s*", "", title, flags=re.IGNORECASE)
    title = re.sub(r"^\[[^\]]{0,40}\]\s*", "", title)
    return _speech_clean(title)[:90]


def _ops_codes_for_speech(task: dict[str, Any]) -> tuple[str, str]:
    """Return (human ref, ops suffix with spaces for TTS)."""
    try:
        from inneros_core_runtime import human_task_id as hti

        refs = hti.owner_reference_bundle(task)
        alias = _speech_clean(str(refs.get("human_task_id") or ""))
        suffix = str(refs.get("short_ops_suffix") or "").strip()
    except Exception:
        alias = ""
        suffix = ""
    tid = str(task.get("task_id") or "")
    if not suffix and tid.startswith("ops_"):
        suffix = tid.replace("ops_", "")[:8]
    suffix_speak = " ".join(list(suffix)) if suffix else ""
    return alias, suffix_speak


def format_spoken(task: dict[str, Any], *, event: str, detail: str = "") -> str:
    provider = str(task.get("assignee") or task.get("preferred_provider") or "InnerOS").strip()
    provider_speak = {
        "codex": "Codex",
        "cursor": "Cursor",
        "antigravity": "Anti Gravity",
        "gemini": "Gemini",
        "ralfia": "Ralf I A",
        "chatgpt": "Chat GPT",
    }.get(provider.lower(), provider)
    ev = (event or "").strip().lower()
    spoken_ev = event_spoken_label(ev)
    alias, suffix_speak = _ops_codes_for_speech(task)
    title = _title_for_speech(task)
    if speech_english():
        bits = [f"InnerOS. Task {spoken_ev}."]
        if suffix_speak:
            bits.append(f"Operation ending {suffix_speak}.")
        if alias:
            bits.append(f"Reference {alias}.")
        if title:
            bits.append(f"Work: {title}.")
        else:
            obj = _speech_clean(str(task.get("objective") or ""))[:80]
            if obj:
                bits.append(f"Objective: {obj}.")
        bits.append(f"Agent {provider_speak}.")
    else:
        ev_key = (ev or "").strip().lower()
        if ev_key in {"authorized", "owner_authorized"}:
            bits = ["Rafael, tarea aprobada."]
        elif ev_key == "completed":
            bits = ["Rafael, tarea finalizada."]
        elif ev_key in {"failed", "failed_pipeline"}:
            bits = ["Rafael, atención, tarea fallida."]
        elif ev_key == "auth_request":
            bits = ["Rafael, hay una tarea pendiente de autorización."]
        else:
            bits = [f"InnerOS. {spoken_ev.capitalize()}."]
        if suffix_speak:
            bits.append(f"Operación terminación {suffix_speak}.")
        if alias:
            bits.append(f"Referencia {alias}.")
        if title:
            bits.append(f"Trabajo: {title}.")
        else:
            obj = _speech_clean(str(task.get("objective") or ""))[:80]
            if obj:
                bits.append(f"Objetivo: {obj}.")
        bits.append(f"Agente {provider_speak}.")
    extra = _speech_clean(detail, strip_internal_ids=True).rstrip(".")[:120]
    if extra:
        bits.append(extra + ".")
    return _speech_clean(" ".join(bits)).replace("..", ".")[:400]


def _db():
    from raphiia_openai import mongo_store

    return mongo_store.get_db()


def _dedupe_key(task_id: str, event: str) -> str:
    return f"alexa_announce:{task_id}:{event}"


def _already_queued_or_spoken(task_id: str, event: str) -> bool:
    if not task_id:
        return False
    try:
        db = _db()
        if db["ralfia_owner_push_dedupe"].find_one({"_id": _dedupe_key(task_id, event)}):
            return True
        if db[QUEUE_COL].find_one(
            {"task_id": task_id, "event": event, "status": {"$in": ["pending", "speaking", "spoken"]}}
        ):
            return True
    except Exception:
        return False
    return False


def _mark_spoken_dedupe(task_id: str, event: str, *, phrase: str, queue_id: str = "") -> None:
    if not task_id:
        return
    try:
        _db()["ralfia_owner_push_dedupe"].update_one(
            {"_id": _dedupe_key(task_id, event)},
            {
                "$set": {
                    "task_id": task_id,
                    "event": event,
                    "channel": "alexa_announce",
                    "phrase": phrase[:200],
                    "queue_id": queue_id or None,
                    "created_at": time.time(),
                }
            },
            upsert=True,
        )
    except Exception:
        pass


def enqueue_announce(
    task: dict[str, Any],
    *,
    event: str,
    detail: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Persist announce in Mongo queue (does not speak yet)."""
    if not enabled() and not force:
        return {"ok": False, "skipped": "alexa_announce_off"}
    tid = str(task.get("task_id") or "")
    ev = (event or "").strip().lower() or "update"
    if not force and _already_queued_or_spoken(tid, ev):
        return {"ok": True, "duplicate": True, "queued": False, "task_id": tid, "event": ev}
    phrase = format_spoken(task, event=ev, detail=detail)
    if not phrase:
        return {"ok": False, "error": "empty_phrase"}
    qid = f"axq_{uuid.uuid4().hex[:16]}"
    doc = {
        "_id": qid,
        "queue_id": qid,
        "task_id": tid,
        "event": ev,
        "phrase": phrase,
        "echo": echo_entity(),
        "priority": int(EVENT_PRIORITY.get(ev, 25)),
        "status": "pending",
        "provider": str(task.get("assignee") or task.get("preferred_provider") or ""),
        "human_task_id": str(task.get("human_task_id") or ""),
        "correlation_id": str(task.get("correlation_id") or ""),
        "execution_node": str(
            task.get("target_execution_node")
            or task.get("execution_node")
            or (task.get("payload") or {}).get("execution_node")
            or ""
        ),
        "created_at": time.time(),
        "speak_eta_sec": estimate_speak_seconds(phrase),
        "attempts": 0,
    }
    try:
        _db()[QUEUE_COL].insert_one(doc)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200], "phrase": phrase}
    return {
        "ok": True,
        "queued": True,
        "queue_id": qid,
        "task_id": tid,
        "event": ev,
        "phrase": phrase,
        "priority": doc["priority"],
        "speak_eta_sec": doc["speak_eta_sec"],
    }


def _speak_now(phrase: str, *, echo: str | None = None) -> dict[str, Any]:
    entity = (echo or echo_entity()).strip()
    try:
        from competition.announce_lib import announce_phrase

        return announce_phrase(phrase, echo_entity=entity)
    except Exception:
        from inneros_core_runtime import homeassistant_client as ha

        if not ha.configured():
            return {"ok": False, "skipped": "ha_not_configured"}
        return ha.call_service(
            "notify",
            "send_message",
            entity_id=entity,
            data={"message": phrase[:900]},
        )


def _acquire_drain_lock(owner: str, *, ttl_sec: float = 120.0) -> bool:
    """Single-flight drain so two workers never speak over each other."""
    now = time.time()
    db = _db()
    col = db[LOCK_COL]
    row = col.find_one({"_id": "drain"})
    if row and float(row.get("expires_at") or 0) > now and row.get("owner") != owner:
        return False
    col.update_one(
        {"_id": "drain"},
        {"$set": {"owner": owner, "expires_at": now + ttl_sec, "updated_at": now}},
        upsert=True,
    )
    again = col.find_one({"_id": "drain"}) or {}
    return again.get("owner") == owner


def _release_drain_lock(owner: str) -> None:
    try:
        _db()[LOCK_COL].delete_one({"_id": "drain", "owner": owner})
    except Exception:
        pass


def queue_stats() -> dict[str, Any]:
    db = _db()
    pending = db[QUEUE_COL].count_documents({"status": "pending"})
    speaking = db[QUEUE_COL].count_documents({"status": "speaking"})
    spoken = db[QUEUE_COL].count_documents({"status": "spoken"})
    failed = db[QUEUE_COL].count_documents({"status": "failed"})
    return {"pending": pending, "speaking": speaking, "spoken": spoken, "failed": failed}


def drain_queue(*, max_items: int = 20, owner: str | None = None) -> dict[str, Any]:
    """Speak pending announces serially. Safe under concurrent callers via lock."""
    if not enabled():
        return {"ok": False, "skipped": "alexa_announce_off"}
    owner = owner or f"drain-{uuid.uuid4().hex[:8]}"
    if not _acquire_drain_lock(owner):
        return {"ok": True, "skipped": "drain_busy", "stats": queue_stats()}
    spoken: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        db = _db()
        col = db[QUEUE_COL]
        for _ in range(max(1, int(max_items))):
            item = col.find_one_and_update(
                {"status": "pending"},
                {
                    "$set": {"status": "speaking", "speaking_at": time.time()},
                    "$inc": {"attempts": 1},
                },
                sort=[("priority", -1), ("created_at", 1)],
            )
            if not item:
                break
            phrase = str(item.get("phrase") or "")
            ha = _speak_now(phrase, echo=str(item.get("echo") or ""))
            if ha.get("ok"):
                col.update_one(
                    {"_id": item["_id"]},
                    {
                        "$set": {
                            "status": "spoken",
                            "spoken_at": time.time(),
                            "ha": {k: ha.get(k) for k in ("ok", "domain", "service", "entity_id") if k in ha},
                        }
                    },
                )
                _mark_spoken_dedupe(
                    str(item.get("task_id") or ""),
                    str(item.get("event") or ""),
                    phrase=phrase,
                    queue_id=str(item.get("_id") or ""),
                )
                spoken.append(
                    {
                        "queue_id": item.get("_id"),
                        "task_id": item.get("task_id"),
                        "event": item.get("event"),
                        "phrase": phrase[:120],
                    }
                )
                # Wait so Echo finishes before next — this is the serial queue.
                time.sleep(float(item.get("speak_eta_sec") or estimate_speak_seconds(phrase)))
            else:
                col.update_one(
                    {"_id": item["_id"]},
                    {
                        "$set": {
                            "status": "pending" if int(item.get("attempts") or 0) < 3 else "failed",
                            "last_error": str(ha.get("error") or ha.get("skipped") or ha)[:300],
                            "failed_at": time.time(),
                        }
                    },
                )
                errors.append({"queue_id": item.get("_id"), "ha": ha})
                break  # stop drain on HA failure; retry later
    finally:
        _release_drain_lock(owner)
    return {
        "ok": not errors,
        "spoken_count": len(spoken),
        "spoken": spoken,
        "errors": errors,
        "stats": queue_stats(),
    }


def announce_ops_event(
    task: dict[str, Any],
    *,
    event: str,
    detail: str = "",
    force: bool = False,
    drain_now: bool | None = None,
) -> dict[str, Any]:
    """Enqueue Alexa announce; optionally kick a short drain.

    Default: enqueue only (worker speaks serially). Set
    INNEROS_ALEXA_DRAIN_INLINE=1 or drain_now=True to also drain a few items
    in-process (still serial, still waits between phrases).
    """
    queued = enqueue_announce(task, event=event, detail=detail, force=force)
    if not queued.get("ok") or queued.get("duplicate"):
        return queued
    inline = drain_now
    if inline is None:
        inline = os.getenv("INNEROS_ALEXA_DRAIN_INLINE", "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    drain_out: dict[str, Any] = {"ok": True, "skipped": "worker_will_drain"}
    if inline:
        drain_out = drain_queue(max_items=3)
    return {**queued, "mode": "queued", "drain": drain_out, "echo": echo_entity()}
