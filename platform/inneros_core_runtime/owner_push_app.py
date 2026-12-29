"""Servicio HTTP InnerOS Owner Push (PWA + decide API). Puerto 8244."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles

from inneros_core_runtime import ops_owner_decision_registry as decisions
from inneros_core_runtime import owner_push_history as inbox
from inneros_core_runtime.owner_push_decide import apply_owner_push_decision
from inneros_core_runtime.owner_push_tokens import public_base_url, sign_decision

STATIC_DIR = Path(__file__).resolve().parent / "static" / "inneros_owner"

app = FastAPI(title="InnerOS Owner Push", version="1.0.0")


@app.get("/health")
def health():
    return {"ok": True, "service": "inneros-owner-push", "public": public_base_url()}


@app.get("/owner-ops/", response_class=HTMLResponse)
def owner_home():
    index = STATIC_DIR / "index.html"
    if index.is_file():
        return FileResponse(index)
    return HTMLResponse("<h1>InnerOS Owner</h1><p>static missing</p>")


_OPS_REF_FIELDS = {
    "_id": 0,
    "task_id": 1,
    "human_task_id": 1,
    "task_alias": 1,
    "correlation_id": 1,
    "source_message_id": 1,
    "title": 1,
    "objective": 1,
    "owner_authorized_at": 1,
    "status": 1,
}


def _attach_owner_refs(row: dict[str, Any]) -> dict[str, Any]:
    from inneros_core_runtime import human_task_id as hti
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    tid = str(row.get("task_id") or "").strip()
    task = {}
    if tid:
        task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, _OPS_REF_FIELDS) or {}
    merged = {**task, **row, "task_id": tid or task.get("task_id")}
    refs = hti.owner_reference_bundle(merged)
    row = {**row, **refs, "owner_reference_line": refs.get("line"), "title": row.get("title") or task.get("title")}
    if not row.get("objective") and task.get("objective"):
        row["objective"] = task.get("objective")
    return row


def _list_pending_merged(limit: int = 20) -> list[dict]:
    """Decisión Atlas + inbox; evita PWA vacía si falta una rama."""
    import time

    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    lim = max(1, min(int(limit), 50))
    now = time.time()
    rows: list[dict] = []
    seen: set[str] = set()

    try:
        reg = decisions.list_pending_authorizations(limit=lim)
    except AttributeError:
        reg = list(
            mongo_store.get_db()["atlas_ops_owner_decisions"].find(
                {
                    "status": {"$in": ["pending", "awaiting_owner_decision"]},
                    "expires_at": {"$gt": now},
                },
                {"_id": 0},
            ).sort("created_at", -1).limit(lim)
        )

    for row in reg:
        tid = str(row.get("task_id") or row.get("_id") or "")
        if not tid or tid in seen:
            continue
        task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, _OPS_REF_FIELDS) or {}
        if task.get("owner_authorized_at"):
            continue
        st = str(task.get("status") or "").lower()
        if st in {
            "completed",
            "done",
            "verification",
            "cancelled",
            "canceled",
            "archived",
            "failed",
            "blocked",
            "superseded",
        }:
            continue
        if st == "waiting_for_binding" and not task.get("owner_authorized_at"):
            continue
        seen.add(tid)
        display_status = row.get("display_status")
        if not display_status and row.get("auth_stale"):
            display_status = "auth_expired"
        rows.append(
            {
                **row,
                "task_id": tid,
                "title": task.get("title") or row.get("title"),
                "objective": task.get("objective"),
                "source": "decision_registry",
                "display_status": display_status or row.get("status") or "pending",
            }
        )

    for row in inbox.list_inbox(limit=lim, kinds=["auth_request"]):
        if str(row.get("status") or "") != "pending":
            continue
        tid = str(row.get("task_id") or "")
        if not tid or tid in seen:
            continue
        task = mongo_store.get_db()[OPS_TASKS_COL].find_one({"task_id": tid}, _OPS_REF_FIELDS | {"status": 1, "owner_authorized_at": 1}) or {}
        st = str(task.get("status") or "").lower()
        if st in {"failed", "blocked", "cancelled", "canceled", "superseded", "completed", "done"}:
            continue
        if st == "waiting_for_binding" and not task.get("owner_authorized_at"):
            continue
        nonce = str(row.get("nonce") or "")
        if not nonce:
            reg_row = mongo_store.get_db()["atlas_ops_owner_decisions"].find_one({"task_id": tid}, {"nonce": 1})
            nonce = str((reg_row or {}).get("nonce") or "")
        seen.add(tid)
        rows.append(
            {
                "task_id": tid,
                "human_task_id": row.get("human_task_id") or tid,
                "provider": row.get("provider") or "?",
                "nonce": nonce,
                "status": "pending",
                "created_at": row.get("created_at"),
                "title": row.get("title"),
                "objective": row.get("message"),
                "source": "inbox",
            }
        )
    rows.sort(key=lambda x: float(x.get("created_at") or 0), reverse=True)
    return [_attach_owner_refs(r) for r in rows[:lim]]


@app.get("/api/owner-ops/pending")
def api_pending(limit: int = 20):
    pending = _list_pending_merged(limit=limit)
    return {"ok": True, "pending": pending, "count": len(pending), "public_url": public_base_url()}


@app.get("/api/owner-ops/active")
def api_active(limit: int = 20):
    """Trabajos ya autorizados o en vuelo — misma clave ops_ + nombre humano en pantalla."""
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from raphiia_openai import mongo_store

    lim = max(1, min(int(limit), 50))
    active_status = {
        "claimed",
        "in_progress",
        "running",
        "verification",
        "awaiting_antigravity_claim",
        "awaiting_cursor_claim",
        "awaiting_codex_claim",
        "awaiting_gemini_claim",
        "awaiting_meta_claim",
        "awaiting_chatgpt_claim",
    }
    rows = list(
        mongo_store.get_db()[OPS_TASKS_COL]
        .find(
            {
                "owner_authorized_at": {"$exists": True, "$ne": None},
                "status": {"$in": sorted(active_status)},
                "execution_stop": {"$ne": True},
            },
            {
                "_id": 0,
                "task_id": 1,
                "human_task_id": 1,
                "task_alias": 1,
                "correlation_id": 1,
                "title": 1,
                "status": 1,
                "assignee": 1,
                "from_agent": 1,
                "source_message_id": 1,
                "updated_at": 1,
                "created_at": 1,
            },
        )
        .sort("updated_at", -1)
        .limit(lim)
    )
    out: list[dict] = []
    for t in rows:
        tid = str(t.get("task_id") or "")
        human = str(t.get("human_task_id") or t.get("task_alias") or t.get("correlation_id") or tid)
        from inneros_core_runtime import human_task_id as hti

        refs = hti.owner_reference_bundle(t)
        out.append(
            {
                **t,
                **refs,
                "ops_label": refs.get("short_line") or f"{tid} · {human}",
                "owner_reference_line": refs.get("line"),
                "human_task_id": human,
            }
        )
    return {"ok": True, "active": out, "count": len(out), "public_url": public_base_url()}


@app.get("/api/owner-ops/task-detail")
def api_task_detail(task_id: str = Query(..., min_length=8)):
    from inneros_core_runtime import ops_task_retry as otr

    return otr.ops_task_failure_digest(task_id.strip())


@app.get("/api/owner-ops/task-bundle")
def api_task_bundle(task_id: str = Query(..., min_length=8)):
    from inneros_core_runtime import ops_task_owner_view as otv

    return otv.ops_task_bundle(task_id.strip())


@app.get("/api/owner-ops/search")
def api_search_tasks(q: str = Query(..., min_length=3), limit: int = 20):
    from inneros_core_runtime import ops_task_owner_view as otv

    return otv.search_ops_tasks(q, limit=limit)


@app.get("/api/owner-ops/tasks-recent")
def api_tasks_recent(limit: int = 35, pending_auth_only: bool = False):
    from inneros_core_runtime import ops_task_owner_view as otv

    return otv.list_recent_ops_tasks(limit=limit, pending_auth_only=pending_auth_only)


class OwnerOpsRetryBody(BaseModel):
    task_id: str = Field(..., min_length=8)
    reason: str = Field(default="owner_retry_from_pwa", max_length=240)


@app.post("/api/owner-ops/retry")
def api_retry_ops(body: OwnerOpsRetryBody):
    from inneros_core_runtime import ops_task_retry as otr

    out = otr.retry_ops_task(body.task_id.strip(), reason=body.reason.strip() or "owner_retry_from_pwa")
    status_code = 200 if out.get("ok") else 400
    return JSONResponse(out, status_code=status_code)


@app.get("/api/owner-ops/lookup")
def api_lookup(needle: str = Query(..., min_length=4, description="msg_…, ops_…, ref humana o correlación")):
    """Resolver ids cruzados: pega lo que te dio ChatGPT o lo que ves en ntfy."""
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime import human_task_id as hti
    from raphiia_openai import mongo_store

    q = str(needle or "").strip()
    col = mongo_store.get_db()[OPS_TASKS_COL]
    task = (
        col.find_one({"task_id": q}, {"_id": 0})
        or col.find_one({"source_message_id": q}, {"_id": 0})
        or col.find_one({"correlation_id": q}, {"_id": 0})
        or col.find_one({"human_task_id": q}, {"_id": 0})
        or col.find_one({"task_alias": q}, {"_id": 0})
    )
    if not task and q.startswith("ops_") and len(q) > 12:
        task = col.find_one({"task_id": {"$regex": f"^{q[:16]}"}}, {"_id": 0})
    if not task:
        return {"ok": False, "error": "not_found", "needle": q}
    refs = hti.owner_reference_bundle(task)
    return {
        "ok": True,
        "needle": q,
        "task_id": task.get("task_id"),
        "source_message_id": task.get("source_message_id"),
        "owner_pocket_line": refs.get("pocket_line"),
        "owner_reference_line": refs.get("line"),
        "owner_say_to_user_es": refs.get("owner_say_to_user_es"),
        "status": task.get("status"),
        "title": task.get("title"),
        "human_task_id": task.get("human_task_id"),
    }


@app.get("/api/owner-ops/history")
def api_history(limit: int = 40, include_ntfy: bool = True):
    from inneros_core_runtime.coordination_live import OPS_TASKS_COL
    from inneros_core_runtime import human_task_id as hti
    from raphiia_openai import mongo_store

    lim = max(1, min(int(limit), 60))
    mongo_items = [
        r
        for r in inbox.list_inbox(limit=lim)
        if not (r.get("kind") == "auth_request" and str(r.get("status") or "") == "pending")
    ]
    terminal_status = {"cancelled", "canceled", "failed", "superseded", "archived", "rejected"}
    terminal_ops = list(
        mongo_store.get_db()[OPS_TASKS_COL]
        .find(
            {
                "status": {"$in": sorted(terminal_status)},
                "updated_at": {"$exists": True},
            },
            {
                "_id": 0,
                "task_id": 1,
                "human_task_id": 1,
                "correlation_id": 1,
                "source_message_id": 1,
                "title": 1,
                "status": 1,
                "cancel_reason": 1,
                "updated_at": 1,
                "created_at": 1,
            },
        )
        .sort("updated_at", -1)
        .limit(lim)
    )
    for t in terminal_ops:
        refs = hti.owner_reference_bundle(t)
        mongo_items.append(
            {
                "kind": "ops_terminal",
                "task_id": t.get("task_id"),
                "status": t.get("status"),
                "title": t.get("title"),
                "cancel_reason": t.get("cancel_reason"),
                "owner_pocket_line": refs.get("pocket_line"),
                "owner_reference_line": refs.get("line"),
                "updated_at": t.get("updated_at"),
                "created_at": t.get("created_at"),
                "source": "ops_tasks",
            }
        )
    def _sort_key(row: dict[str, Any]) -> float:
        raw = row.get("updated_at") or row.get("created_at")
        if hasattr(raw, "timestamp"):
            return float(raw.timestamp())
        try:
            return float(raw or 0)
        except (TypeError, ValueError):
            return 0.0

    mongo_items.sort(key=_sort_key, reverse=True)
    return {
        "ok": True,
        "items": mongo_items[:lim],
        "public_url": public_base_url(),
        "ntfy_cache": inbox.fetch_ntfy_topic_cache(limit=min(lim, 30)) if include_ntfy else [],
    }


def _decide_result_html(*, title: str, body: str, ok: bool, task_id: str = "") -> str:
    accent = "#4ade80" if ok else "#f87171"
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta http-equiv="refresh" content="4;url=/owner-ops/"/>
<title>InnerOS · {title}</title>
<style>
  body {{ margin:0; min-height:100dvh; display:flex; align-items:center; justify-content:center;
    font-family:system-ui,sans-serif; background:#0f172a; color:#e2e8f0; padding:1.25rem; }}
  .box {{ max-width:22rem; text-align:center; background:#1e293b; border:1px solid #334155;
    border-radius:16px; padding:1.5rem 1.25rem; }}
  h1 {{ margin:0 0 .75rem; font-size:1.35rem; color:{accent}; }}
  p {{ margin:.5rem 0; line-height:1.45; font-size:.95rem; color:#cbd5e1; }}
  .tid {{ font-size:.8rem; color:#94a3b8; word-break:break-all; }}
  a {{ display:inline-block; margin-top:1rem; color:#38bdf8; font-weight:600; text-decoration:none; }}
</style></head>
<body><div class="box">
  <h1>{title}</h1>
  <p>{body}</p>
  {"<p class='tid'>" + task_id + "</p>" if task_id else ""}
  <p style="font-size:.78rem;color:#64748b">Volviendo al panel en 4 s…</p>
  <a href="/owner-ops/">Ir a InnerOS Owner</a>
</div></body></html>"""


@app.get("/owner-ops/decide")
def owner_decide(
    request: Request,
    task_id: str = Query(...),
    nonce: str = Query(...),
    decision: str = Query(...),
    token: str = Query(""),
):
    out = apply_owner_push_decision(task_id=task_id, nonce=nonce, decision=decision, token=token)
    wants_json = "application/json" in (request.headers.get("accept") or "")
    if out.get("ok"):
        if decision == "approve":
            if out.get("authorize_ok", True):
                title, body = "Aprobada", "La autorización quedó registrada. Te avisaremos cuando la tarea avance o termine."
            else:
                title, body = "Aprobada (parcial)", str(
                    out.get("message") or "Autorización guardada; el IDE aún debe tomar la tarea en Intel."
                )
        else:
            title, body = "Cancelada", "La solicitud fue cancelada. No se ejecutará."
        html = _decide_result_html(title=title, body=body, ok=True, task_id=task_id)
        if wants_json:
            return JSONResponse(out)
        return HTMLResponse(html)
    err = str(out.get("error") or "No se pudo aplicar la decisión")
    hint = {
        "invalid_token": "Enlace caducado. Abre InnerOS → Pendientes y vuelve a intentar.",
        "decision_already_resolved": "Ya habías decidido esta tarea antes.",
        "decision_not_found_or_expired": "La solicitud expiró. Pide un nuevo canario o autorización.",
    }.get(err, err)
    html = _decide_result_html(title="No se pudo", body=hint, ok=False, task_id=task_id)
    if wants_json:
        return JSONResponse(out, status_code=400)
    return HTMLResponse(html, status_code=200)


class OwnerNlCreateBody(BaseModel):
    text: str = Field(..., min_length=8, max_length=4000)
    execution_node: str | None = None
    assignee: str | None = None
    idempotency_key: str | None = None


@app.get("/api/owner-ops/nl-create-config")
def nl_create_config():
    from inneros_core_runtime.owner_pwa_nl_create import owner_create_key_configured

    return {
        "ok": True,
        "enabled": owner_create_key_configured(),
        "hint": (
            "Configura INNEROS_OWNER_PWA_CREATE_KEY en el servidor y guárdala en esta pestaña."
            if not owner_create_key_configured()
            else "Escribe en lenguaje natural; recibirás ntfy si hace falta autorización."
        ),
    }


@app.post("/api/owner-ops/nl-create")
def nl_create(
    body: OwnerNlCreateBody,
    x_inneros_owner_key: str | None = Header(None, alias="X-InnerOS-Owner-Key"),
):
    from inneros_core_runtime import owner_pwa_nl_create as nl
    from inneros_core_runtime import coordination_live as icl

    if not nl.owner_create_key_configured():
        return JSONResponse(
            {"ok": False, "error": "create_disabled", "hint": nl_create_config()["hint"]},
            status_code=503,
        )
    if not nl.verify_owner_create_key(x_inneros_owner_key):
        return JSONResponse({"ok": False, "error": "invalid_owner_key"}, status_code=403)

    parsed = nl.parse_owner_nl_request(
        body.text,
        execution_node=body.execution_node,
        assignee=body.assignee,
    )
    if not parsed.get("ok"):
        return JSONResponse(parsed, status_code=400)

    idem = (body.idempotency_key or parsed.get("idempotency_key") or "").strip()
    out = icl.create_ops_task(
        parsed["assignee"],
        parsed["title"],
        objective=parsed["objective"],
        from_agent="owner_pwa",
        correlation_id=f"PWA-NL-{idem[:16].upper()}",
        execution_node=parsed.get("execution_node"),
        idempotency_key=idem,
        payload=parsed.get("payload"),
        human_task_id=f"PWA-{idem[:10].upper()}",
    )
    status_code = 200 if out.get("ok") else 400
    return JSONResponse({"ok": bool(out.get("ok")), "parse": parsed, "create": out}, status_code=status_code)


@app.get("/owner-ops/github-decide")
def owner_github_decide(
    request: Request,
    auth_id: str = Query(...),
    nonce: str = Query(...),
    decision: str = Query(...),
    token: str = Query(""),
):
    from inneros_core_runtime.github_authorization import decide_github_owner_approval

    out = decide_github_owner_approval(
        auth_id=auth_id,
        nonce=nonce,
        decision=decision,
        token=token,
    )
    wants_json = "application/json" in (request.headers.get("accept") or "")
    if out.get("ok"):
        full_repo = str(out.get("full_repo") or "")
        if decision == "approve":
            title = "Repo privado aprobado"
            body = (
                f"Autorización de un solo uso activada para crear {full_repo} (private=true). "
                f"ChatGPT ya puede ejecutar github.repo.create.private.v1 con auth_id={auth_id}."
            )
        else:
            title = "Solicitud GitHub cancelada"
            body = f"La solicitud {auth_id} para {full_repo} fue revocada. No se creará ningún repositorio."
        if wants_json:
            return JSONResponse(out)
        return HTMLResponse(_decide_result_html(title=title, body=body, ok=True, task_id=auth_id))
    err = str(out.get("error") or "No se pudo aplicar la decisión")
    hint = {
        "invalid_token": "Enlace inválido o caducado.",
        "decision_already_resolved": "Esta solicitud GitHub ya fue decidida anteriormente.",
        "decision_not_found_or_expired": "La solicitud expiró o no existe. Pide una nueva autorización.",
    }.get(err, err)
    if wants_json:
        return JSONResponse(out, status_code=int(out.get("status") or 400))
    return HTMLResponse(_decide_result_html(title="No se pudo", body=hint, ok=False, task_id=auth_id), status_code=200)


@app.get("/api/owner-ops/sign-links")
def sign_links(task_id: str = Query(...), nonce: str = Query(...)):
    base = public_base_url()
    return {
        "approve": f"{base}/owner-ops/decide?task_id={task_id}&nonce={nonce}&decision=approve&token={sign_decision(task_id=task_id, nonce=nonce, decision='approve')}",
        "cancel": f"{base}/owner-ops/decide?task_id={task_id}&nonce={nonce}&decision=cancel&token={sign_decision(task_id=task_id, nonce=nonce, decision='cancel')}",
    }


if STATIC_DIR.is_dir():
    app.mount("/owner-ops/static", StaticFiles(directory=STATIC_DIR), name="owner_static")