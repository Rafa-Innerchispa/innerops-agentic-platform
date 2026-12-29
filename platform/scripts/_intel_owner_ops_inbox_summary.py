#!/usr/bin/env python3
"""Resumen owner: tareas abiertas con título y alias humano (sin jerga)."""
from __future__ import annotations

import json
import sys

import pymongo

db = pymongo.MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
col = db["ralfia_ops_tasks"]
OPEN = {
    "queued",
    "waiting",
    "blocked",
    "claimed",
    "running",
    "in_progress",
    "verification",
    "awaiting_cursor_claim",
    "awaiting_codex_claim",
    "awaiting_antigravity_claim",
    "awaiting_gemini_claim",
    "awaiting_chatgpt_claim",
    "awaiting_meta_claim",
    "awaiting_ide_claim",
    "pending_human_review",
}
rows = list(
    col.find(
        {"status": {"$in": sorted(OPEN)}},
        {
            "_id": 0,
            "task_id": 1,
            "human_task_id": 1,
            "title": 1,
            "status": 1,
            "assignee": 1,
            "priority": 1,
            "correlation_id": 1,
            "payload.execution_lane": 1,
        },
    )
    .sort("updated_at", -1)
    .limit(25)
)
out = []
for r in rows:
    payload = r.get("payload") if isinstance(r.get("payload"), dict) else {}
    lane = payload.get("execution_lane") or r.get("execution_lane") or "?"
    out.append(
        {
            "indice_tecnico": r.get("task_id"),
            "nombre_corto": r.get("human_task_id") or "",
            "titulo": (r.get("title") or "")[:120],
            "estado": r.get("status"),
            "agente": r.get("assignee"),
            "carril": str(lane)[:20],
            "prioridad": r.get("priority"),
        }
    )
print(json.dumps({"abiertas": len(out), "tareas": out}, indent=2, ensure_ascii=False))