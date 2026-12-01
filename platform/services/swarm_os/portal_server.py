import os
import json
import uuid
import hashlib
import logging
import re
import shutil
import socket
import sys
from datetime import datetime, timezone
from fastapi import FastAPI, Form, Cookie, Depends, HTTPException, status, Body
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
import pymongo

RAPHIIA_ROOT = os.environ.get("RAPHIIA_ROOT", "/home/rlopez/projects/raphiia-openai")
if RAPHIIA_ROOT not in sys.path:
    sys.path.insert(0, RAPHIIA_ROOT)

from raphiia_openai import portal_bridge  # noqa: E402
from raphiia_openai.ops_routes import router as ops_router  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

app = FastAPI(title="Ralphi IA Control Center")
app.include_router(ops_router)

try:
    from raphiia_openai.oauth_legal import register_legal_routes
    from raphiia_openai.oauth_ui import mount_oauth_static

    mount_oauth_static(app)
    register_legal_routes(app)
except ImportError:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PORTAL_DIR = os.path.join(BASE_DIR, "portal")
SERVICES_JSON = os.path.join(PORTAL_DIR, "services.json")
SERVICES_BACKUP_DIR = os.path.join(PORTAL_DIR, "backups")

ACTIVE_SESSIONS = {}

def get_db():
    try:
        # Use hackathon_autopilot to share the users collection
        client = pymongo.MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=2000)
        return client["hackathon_autopilot"]
    except Exception as e:
        logging.error(f"Error connecting to MongoDB: {e}")
        return None

async def get_current_user(session_token: str = Cookie(None)):
    if not session_token:
        return None
    db = get_db()
    if db is not None:
        try:
            sess = db.sessions.find_one({"session_token": session_token})
            if sess:
                return sess["username"]
        except Exception as e:
            logging.error(f"Error verifying session: {e}")
    return None

def get_user_record(username: str | None):
    if not username:
        return None
    db = get_db()
    if db is not None:
        try:
            return db.users.find_one({"username": username}, {"password_hash": 0})
        except Exception as e:
            logging.error(f"Error querying user record: {e}")
    return None

def is_admin_user(username: str | None) -> bool:
    user = get_user_record(username)
    role = (user or {}).get("role", "")
    return username in {"admin", "rlopez"} or role == "admin"

def load_services_config():
    if os.path.exists(SERVICES_JSON):
        with open(SERVICES_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"featured": [], "services": []}

def save_services_config(config: dict):
    os.makedirs(SERVICES_BACKUP_DIR, exist_ok=True)
    if os.path.exists(SERVICES_JSON):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        shutil.copy2(SERVICES_JSON, os.path.join(SERVICES_BACKUP_DIR, f"services.{stamp}.json"))
    tmp_path = f"{SERVICES_JSON}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, SERVICES_JSON)

def port_is_open(host: str, port: int, timeout: float = 0.45) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False

def service_items(config: dict):
    for item in config.get("featured", []):
        yield item
    for item in config.get("services", []):
        yield item

def safe_service_payload(payload: dict) -> dict:
    service_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(payload.get("id", "")).strip().lower()).strip("-")
    if not service_id:
        raise HTTPException(status_code=400, detail="ID invalido")
    name = str(payload.get("name", "")).strip()
    desc = str(payload.get("desc", "")).strip()
    section = str(payload.get("section", "")).strip() or "Servicios"
    if not name or not desc:
        raise HTTPException(status_code=400, detail="Nombre y descripcion son obligatorios")
    try:
        port = int(payload.get("port"))
    except Exception:
        raise HTTPException(status_code=400, detail="Puerto invalido")
    if port < 1 or port > 65535:
        raise HTTPException(status_code=400, detail="Puerto fuera de rango")
    company = str(payload.get("company", "both")).strip()
    if company not in {"both", "pcdoctor", "innerchispa"}:
        company = "both"
    path = str(payload.get("path", "")).strip()
    if path and not path.startswith("/"):
        path = f"/{path}"
    item = {
        "id": service_id,
        "section": section,
        "company": company,
        "name": name,
        "desc": desc,
        "port": port,
        "path": path,
        "icon": str(payload.get("icon", "▣")).strip() or "▣",
    }
    if payload.get("web") is False:
        item["web"] = False
    public_url = str(payload.get("public_url", "") or payload.get("publicUrl", "")).strip()
    if public_url:
        item["public_url"] = public_url
    return item

@app.get("/projects")
async def projects_redirect(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login")
    return RedirectResponse(url="/#project-panel")

@app.get("/", response_class=HTMLResponse)
async def get_portal(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login")
    
    index_path = os.path.join(PORTAL_DIR, "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            content = f.read()
            # Inject username
            content = content.replace("<h1>Ralphi IA v2.0</h1>", f"<h1>Ralphi IA v2.0 <span style='font-size:1rem;font-weight:normal;color:#8b5cf6;'>(Usuario: {user})</span></h1>")
            response = HTMLResponse(content=content)
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            return response
    return HTMLResponse(content="<h1>index.html not found</h1>", status_code=404)

@app.get("/login", response_class=HTMLResponse)
async def get_login_page(user: str = Depends(get_current_user)):
    if user:
        return RedirectResponse(url="/")
    
    from raphiia_openai.oauth_ui import portal_login_page_html

    return HTMLResponse(content=portal_login_page_html())

@app.post("/api/auth/login")
async def login(username: str = Form(...), password: str = Form(...)):
    db = get_db()
    if db is not None:
        try:
            password_hash = hashlib.sha256(password.encode()).hexdigest()
            user = db.users.find_one({"username": username, "password_hash": password_hash})
            if user:
                session_token = str(uuid.uuid4())
                db.sessions.update_one(
                    {"username": username},
                    {"$set": {"session_token": session_token}},
                    upsert=True
                )
                response = RedirectResponse(url="/", status_code=303)
                response.set_cookie(key="session_token", value=session_token, httponly=True)
                return response
            else:
                return HTMLResponse(content="<h3>Usuario o contraseña incorrectos. <a href='/login'>Intentar de nuevo</a></h3>", status_code=401)
        except Exception as e:
            return HTMLResponse(content=f"<h3>Error: {e}</h3>", status_code=500)
    return HTMLResponse(content="<h3>Sin conexión a DB.</h3>", status_code=500)

@app.post("/api/auth/register")
async def register(username: str = Form(...), password: str = Form(...)):
    db = get_db()
    if db is not None:
        try:
            existing = db.users.find_one({"username": username})
            if existing:
                return HTMLResponse(content="<h3>El usuario ya existe. <a href='/login'>Intentar de nuevo</a></h3>", status_code=400)
            
            password_hash = hashlib.sha256(password.encode()).hexdigest()
            new_user = {
                "username": username,
                "password_hash": password_hash,
                "role": "user"
            }
            db.users.insert_one(new_user)
            
            session_token = str(uuid.uuid4())
            db.sessions.update_one(
                {"username": username},
                {"$set": {"session_token": session_token}},
                upsert=True
            )
            response = RedirectResponse(url="/", status_code=303)
            response.set_cookie(key="session_token", value=session_token, httponly=True)
            return response
        except Exception as e:
            return HTMLResponse(content=f"<h3>Error: {e}</h3>", status_code=500)
    return HTMLResponse(content="<h3>Sin conexión a DB.</h3>", status_code=500)

@app.post("/api/auth/logout")
async def logout(session_token: str = Cookie(None)):
    db = get_db()
    if db is not None and session_token:
        try:
            db.sessions.delete_one({"session_token": session_token})
        except Exception as e:
            logging.error(f"Error deleting session: {e}")
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(key="session_token")
    return response

@app.get("/services.json")
async def get_services(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    response = JSONResponse(content=load_services_config())
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response

@app.get("/api/portal/overview")
async def portal_overview(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    record = get_user_record(user) or {"username": user}
    config = load_services_config()
    mongo_summary = {"ok": False, "counts": {}}
    latest_ideas = []
    latest_pipeline = []
    try:
        client = pymongo.MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=1200)
        db = client["pcdoctor_swarm"]
        collections = [
            "clients",
            "ideas",
            "editorial_pipeline",
            "raphiia_openai_conversations",
            "raphiia_openai_messages",
            "chat_messages",
        ]
        mongo_summary = {
            "ok": True,
            "db": "pcdoctor_swarm",
            "counts": {name: db[name].count_documents({}) for name in collections},
        }
        latest_ideas = [
            {
                "_id": str(doc.get("_id")),
                "title": doc.get("title", ""),
                "status": doc.get("status", ""),
                "created_at": doc.get("created_at", ""),
                "tags": doc.get("tags", []),
                "body": (doc.get("body") or doc.get("content") or "")[:240],
            }
            for doc in db["ideas"].find({}, {"title": 1, "status": 1, "created_at": 1, "tags": 1, "body": 1, "content": 1})
            .sort("created_at", -1)
            .limit(6)
        ]
        latest_pipeline = [
            {
                "_id": str(doc.get("_id")),
                "title": doc.get("title", ""),
                "status": doc.get("status", ""),
                "channel": doc.get("channel", ""),
                "created_at": doc.get("created_at", ""),
                "markdown": (doc.get("markdown") or doc.get("body") or "")[:240],
            }
            for doc in db["editorial_pipeline"].find({}, {"title": 1, "status": 1, "channel": 1, "created_at": 1, "markdown": 1, "body": 1})
            .sort("created_at", -1)
            .limit(6)
        ]
    except Exception as e:
        mongo_summary = {"ok": False, "error": str(e), "counts": {}}
    content = {
        "portal_ok": True,
        "user": {
            "username": user,
            "role": record.get("role", "user"),
            "is_admin": is_admin_user(user),
        },
        "service_count": len(list(service_items(config))),
        "mcp_hint": "127.0.0.1:8102/mcp",
        "mongo": mongo_summary,
        "latest_ideas": latest_ideas,
        "latest_pipeline": latest_pipeline,
    }
    content = portal_bridge.enrich_portal_overview(content)
    response = JSONResponse(content=content)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response

@app.get("/api/services/status")
async def services_status(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    config = load_services_config()
    enriched = portal_bridge.services_health_enriched(config)
    response = JSONResponse(content=enriched)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response

@app.post("/api/services")
async def add_service(payload: dict = Body(...), user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo admin puede registrar servicios")
    item = safe_service_payload(payload)
    target = "featured" if payload.get("target") == "featured" else "services"
    config = load_services_config()
    config.setdefault("featured", [])
    config.setdefault("services", [])
    existing_ids = {entry.get("id") for entry in service_items(config)}
    if item["id"] in existing_ids:
        raise HTTPException(status_code=409, detail="Ya existe un servicio con ese ID")
    config[target].append(item)
    save_services_config(config)
    return JSONResponse(content={"ok": True, "service": item, "target": target})

@app.get("/assets/{filename}")
async def get_assets(filename: str):
    from fastapi.responses import FileResponse
    asset_path = os.path.join(PORTAL_DIR, "assets", filename)
    if os.path.exists(asset_path):
        return FileResponse(asset_path)
    return HTMLResponse(content="Not Found", status_code=404)

@app.get("/api/users")
async def get_users_list(user: str = Depends(get_current_user)):
    if not user:
         raise HTTPException(status_code=401, detail="No autorizado")
    db = get_db()
    usernames = []
    if db is not None:
        try:
            users = db.users.find({}, {"username": 1, "_id": 0})
            usernames = [u["username"] for u in users]
        except Exception as e:
            logging.error(f"Error querying users: {e}")
    return JSONResponse(content=usernames)


@app.get("/api/system/resources")
async def api_system_resources(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    return JSONResponse(content=portal_bridge.system_resources())


@app.get("/api/ports/registry")
async def api_ports_registry(
    user: str = Depends(get_current_user),
    operational_only: bool = True,
    all_ports: bool = False,
):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    return JSONResponse(
        content=portal_bridge.ports_registry(operational_only=not all_ports and operational_only)
    )


@app.get("/api/oauth/users")
async def api_oauth_users(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo admin")
    return JSONResponse(content=portal_bridge.oauth_users_payload())


@app.get("/api/oauth/clients")
async def api_oauth_clients(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo admin")
    return JSONResponse(content=portal_bridge.oauth_clients_payload())


@app.post("/api/oauth/users/{username}/revoke")
async def api_oauth_revoke_user(username: str, user: str = Depends(get_current_user)):
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo admin")
    return JSONResponse(content=portal_bridge.revoke_user_tokens(username))


@app.post("/api/oauth/tokens/revoke-all")
async def api_oauth_revoke_all(user: str = Depends(get_current_user)):
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo admin")
    return JSONResponse(content=portal_bridge.revoke_all_oauth_tokens())


@app.post("/api/oauth/users")
async def api_oauth_save_user(payload: dict = Body(...), user: str = Depends(get_current_user)):
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo admin")
    db = get_db()
    if db is None:
        raise HTTPException(status_code=500, detail="Sin DB")
    username = str(payload.get("username", "")).strip()
    if not username:
        raise HTTPException(status_code=400, detail="username required")
    patch = {
        "role": payload.get("role", "user"),
        "oauth_enabled": bool(payload.get("oauth_enabled")),
        "oauth_scopes": payload.get("oauth_scopes") or [],
    }
    password = payload.get("password")
    if password:
        patch["password_hash"] = hashlib.sha256(str(password).encode()).hexdigest()
    db.users.update_one({"username": username}, {"$set": patch, "$setOnInsert": {"username": username}}, upsert=True)
    return JSONResponse(content={"ok": True, "user": {"username": username, **patch}})


@app.get("/api/ops/summary")
async def api_ops_summary(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    return JSONResponse(content=portal_bridge.ops_overview_payload())
