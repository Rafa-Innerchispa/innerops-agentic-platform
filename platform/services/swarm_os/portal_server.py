import os
import json
import uuid
import hashlib
import base64
import hmac
import logging
import re
import shutil
import socket
import sys
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse
from fastapi import FastAPI, Form, Cookie, Depends, HTTPException, status, Body, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
import pymongo

RAPHIIA_ROOT = os.environ.get("RAPHIIA_ROOT", "/home/rlopez/projects/raphiia-openai")
if RAPHIIA_ROOT not in sys.path:
    sys.path.insert(0, RAPHIIA_ROOT)

from raphiia_openai import portal_bridge  # noqa: E402
from raphiia_openai.ops_routes import router as ops_router  # noqa: E402
from portal_live import events_snapshot, github_snapshot  # noqa: E402

try:
    from inneros_core_runtime import oauth_store as _inneros_oauth_store
    from inneros_core_runtime import voice_auth as _voice_auth
except Exception:
    _inneros_oauth_store = None
    _voice_auth = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

app = FastAPI(title="Ralphi IA Control Center")
app.include_router(ops_router)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PORTAL_DIR = os.path.join(BASE_DIR, "portal")
SERVICES_JSON = os.path.join(PORTAL_DIR, "services.json")
SERVICES_BACKUP_DIR = os.path.join(PORTAL_DIR, "backups")
PORTAL_ADMIN_EMAIL_TO_USERNAME = {
    "rlopez@innerchispa.us": "rlopez",
    "rafagye@gmail.com": "rafagye",
}
PORTAL_LOGIN_STATES_COL = "inneros_portal_login_states"
PORTAL_SESSION_TTL_SECONDS = 7 * 24 * 3600
VOICE_GOOGLE_START_URL = os.getenv(
    "PORTAL_VOICE_GOOGLE_START_URL",
    "https://voz.pcdoctor.ai/api/voice/auth/google",
).strip()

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
            sess = db.sessions.find_one(
                {
                    "session_token": session_token,
                    "expires_at_epoch": {"$gt": int(time.time())},
                }
            )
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
    if not user:
        return False
    email = str(user.get("google_email") or "").strip().lower()
    canonical_username = PORTAL_ADMIN_EMAIL_TO_USERNAME.get(email)
    return (
        bool(canonical_username)
        and str(username or "").strip().lower() == canonical_username
        and str(user.get("role") or "").lower() == "admin"
    )


def _portal_base_for_request(request) -> str:
    """Return only a known portal origin; never reflect an arbitrary Host header."""
    host = str(request.headers.get("host") or "").strip().lower()
    allowed_local = {"192.168.1.4:2002", "localhost:2002", "127.0.0.1:2002"}
    if host == "inneros.innerchispa.us":
        return "https://inneros.innerchispa.us"
    if host in allowed_local:
        return f"http://{host}"
    configured = os.getenv("INNEROS_PORTAL_PUBLIC_URL", "").strip().rstrip("/")
    if configured == "https://inneros.innerchispa.us":
        return configured
    raise HTTPException(status_code=400, detail="portal_host_not_allowed")


def _same_origin_request(request, expected_origin: str) -> bool:
    """Validate browser CSRF metadata for same-origin state-changing requests.

    Modern fetch() calls send Origin. Native form posts may omit Origin, so we
    accept the browser-controlled Sec-Fetch-Site marker or a same-origin
    Referer. Cross-site metadata is always rejected; no client-supplied token
    is trusted here.
    """
    origin = str(request.headers.get("origin") or "").strip().rstrip("/")
    if origin and origin.lower() != "null":
        return origin == expected_origin
    fetch_site = str(request.headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site == "same-origin":
        return True
    referer = str(request.headers.get("referer") or "").strip()
    if referer:
        parsed = urlparse(referer)
        referer_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        return referer_origin == expected_origin
    return False


def _set_portal_session(db, username: str, response, *, request, auth_provider: str, google_email: str | None = None):
    token = secrets.token_urlsafe(36)
    expires_at = int(time.time()) + PORTAL_SESSION_TTL_SECONDS
    db.sessions.update_one(
        {"username": username},
        {
            "$set": {
                "username": username,
                "session_token": token,
                "auth_provider": auth_provider,
                "created_at_epoch": int(time.time()),
                "expires_at_epoch": expires_at,
                **({"google_email": google_email} if google_email else {}),
            }
        },
        upsert=True,
    )
    forwarded_proto = str(request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=PORTAL_SESSION_TTL_SECONDS,
        path="/",
    )
    return response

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
    return RedirectResponse(url="/clasico#project-panel")

@app.get("/", response_class=HTMLResponse)
async def get_portal(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login")
    home_path = os.path.join(PORTAL_DIR, "home_v2.html")
    if os.path.exists(home_path):
        with open(home_path, "r", encoding="utf-8") as f:
            response = HTMLResponse(content=f.read())
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return response
    return RedirectResponse(url="/clasico")


@app.get("/clasico", response_class=HTMLResponse)
async def get_portal_classic(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login")
    if not is_admin_user(user):
        return RedirectResponse(url="/", status_code=303)
    index_path = os.path.join(PORTAL_DIR, "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            content = f.read().replace("<h1>Ralphi IA v2.0</h1>", f"<h1>Ralphi IA v2.0 <span style='font-size:1rem;font-weight:normal;color:#8b5cf6;'>(Usuario: {user})</span></h1>")
            response = HTMLResponse(content=content)
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            return response
    return HTMLResponse(content="<h1>index.html not found</h1>", status_code=404)


@app.get("/api/home/catalog")
async def api_home_catalog(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    from home_catalog import catalog_for
    record = get_user_record(user)
    response = JSONResponse(content=catalog_for(record, user))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.get("/eventos", response_class=HTMLResponse)
async def portal_events_page(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    events_path = os.path.join(PORTAL_DIR, "events.html")
    if not os.path.exists(events_path):
        raise HTTPException(status_code=404, detail="events page not found")
    with open(events_path, "r", encoding="utf-8") as f:
        response = HTMLResponse(content=f.read())
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.get("/api/portal/events")
def api_portal_events(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    response = JSONResponse(content=events_snapshot())
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.get("/api/portal/github")
def api_portal_github(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    response = JSONResponse(content=github_snapshot())
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


def _portal_b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@app.get("/workforce/sso")
async def workforce_sso(user: str = Depends(get_current_user)):
    """One-click SSO handoff from the portal session to Workforce AI."""
    if not user:
        return RedirectResponse(url="/login")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    secret = os.getenv("INNEROS_WORKFORCE_HANDOFF_SECRET", "").strip()
    subject = os.getenv("INNEROS_WORKFORCE_ADMIN_USER_ID", "").strip()
    base = os.getenv("INNEROS_WORKFORCE_SSO_URL", "https://workforce.creatorcore.ai").strip().rstrip("/")
    if not secret or not subject or not base:
        raise HTTPException(status_code=503, detail="workforce_sso_not_configured")
    audience = urlparse(base).hostname or "workforce.creatorcore.ai"
    now = int(time.time())
    payload = {
        "sub": subject,
        "companyId": os.getenv("INNEROS_WORKFORCE_ADMIN_COMPANY", "pcdoctor").strip(),
        "role": os.getenv("INNEROS_WORKFORCE_ADMIN_ROLE", "superadmin").strip(),
        "moduleId": "inneros-admin",
        "name": os.getenv("INNEROS_WORKFORCE_ADMIN_NAME", "Rafael Lopez").strip(),
        "exp": now + 90,
        "aud": audience,
    }
    body = _portal_b64url(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    signature = _portal_b64url(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    token = f"{body}.{signature}"
    target = f"{base}/app/auth/handoff?{urlencode({'token': token, 'redirect': '/app/modules'})}"
    response = RedirectResponse(url=target, status_code=302)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/accounting/pcdoctor", response_class=HTMLResponse)
async def accounting_pcdoctor_status(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    return HTMLResponse(
        """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Contabilidad PC Doctor · InnerOS</title><body style="font:16px system-ui;margin:0;background:#0b1320;color:#eaf3f8"><main style="max-width:820px;margin:8vh auto;padding:24px"><a href="/" style="color:#a4e4de">← Inicio InnerOS</a><h1>Contabilidad PC Doctor</h1><p>ERPNext v16 + localización Ecuador, ejecutándose en el piloto local del Intel 1.4.</p><ul><li>Plan de cuentas NIIF y maestros PC Doctor sincronizados desde el espejo Contífico.</li><li>El piloto ha creado borradores de cotizaciones/facturas; no se ha emitido SRI ni publicado un asiento contable.</li><li>Contífico sigue siendo el sistema activo mientras se completa el paralelo y la conciliación.</li><li><b>Acceso directo a ERPNext:</b> pendiente de vincular esta instancia a OAuth/InnerOS y configurar el dominio seguro.</li></ul><p style="color:#f4b94f">No introduzcas credenciales de producción en el sitio de prueba.</p></main></body></html>""",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@app.get("/accounting/urbanizations", response_class=HTMLResponse)
async def accounting_urbanizations_status(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    return HTMLResponse(
        """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Urbanizaciones · InnerOS</title><body style="font:16px system-ui;margin:0;background:#0b1320;color:#eaf3f8"><main style="max-width:820px;margin:8vh auto;padding:24px"><a href="/" style="color:#a4e4de">← Inicio InnerOS</a><h1>Urbanizaciones y condominios</h1><p>El motor liviano propuesto es ERPClaw, con un libro aislado por urbanización, integrado por InnerOS/Ralfi.</p><ul><li>Casos previstos: alícuotas ordinarias/extraordinarias, pagos, aprobaciones, gastos, áreas sociales, reservas y comunicados.</li><li>ERPClaw fue evaluado con SQLite en Intel; el servicio no está instalado en AMD ni publicado en la nube.</li><li>Faltan el piloto en AMD, integración con Access One, tenant provisioning, OAuth del portal y revisión de backups.</li></ul><p style="color:#f4b94f">Este módulo aún no está habilitado para residentes ni administradores de edificios.</p></main></body></html>""",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@app.get("/mcp", response_class=HTMLResponse)
async def ralfi_mcp_config(user: str = Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    return HTMLResponse(
        """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Ralfi MCP · InnerOS</title><style>
:root{color-scheme:dark;--bg:#070d17;--card:#0e1a2c;--line:rgba(132,178,214,.2);--text:#edf4fb;--muted:#9db0c5;--dim:#6d8299;--teal:#6ee7f9;--gold:#f6c76b}*{box-sizing:border-box}body{margin:0;min-height:100vh;background:radial-gradient(circle at 15% 0%,rgba(30,100,130,.4),transparent 34rem),linear-gradient(180deg,var(--bg),#0a1322);color:var(--text);font:15px/1.55 Inter,ui-sans-serif,system-ui,sans-serif}.wrap{width:min(980px,92vw);margin:0 auto;padding:32px 0 50px}a{color:var(--teal);text-decoration:none}.back{display:inline-flex;gap:8px;align-items:center;font-size:13px;margin-bottom:22px}.kicker{color:var(--teal);font:700 11px ui-monospace,monospace;letter-spacing:.16em;text-transform:uppercase}h1{font-size:clamp(34px,5vw,54px);line-height:1.04;letter-spacing:-.05em;margin:10px 0 12px}p.lead{color:var(--muted);font-size:16px;max-width:760px;margin:0 0 26px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}.card{border:1px solid var(--line);border-radius:18px;background:linear-gradient(155deg,rgba(18,34,56,.9),rgba(9,18,32,.9));padding:20px;box-shadow:0 18px 50px rgba(0,0,0,.22)}.card h2{margin:0 0 6px;font-size:16px}.card p{margin:0 0 14px;color:var(--muted);font-size:13px}.endpoint{display:block;background:#081321;border:1px solid rgba(110,231,249,.2);border-radius:11px;padding:11px 12px;font:12px ui-monospace,monospace;color:var(--teal);word-break:break-all;margin:7px 0}.tag{display:inline-block;font:700 9px ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--gold);border:1px solid rgba(246,199,107,.3);background:rgba(246,199,107,.08);border-radius:999px;padding:4px 8px;margin-bottom:10px}.note{margin-top:22px;border:1px solid rgba(246,199,107,.24);background:rgba(246,199,107,.06);border-radius:16px;padding:16px 18px;color:#d9c89e;font-size:13px}.note b{color:var(--gold)}
</style><div class="wrap"><a class="back" href="/">← Inicio InnerOS</a><div class="kicker">Avanzado · agentes autorizados</div><h1>Ralfi MCP</h1><p class="lead">Puerta de herramientas para Ralfi IA, Codex, Cursor, Antigravity y agentes autorizados. No es una página para abrir en el navegador como un chat: los clientes MCP se conectan con OAuth o token Bearer y permisos explícitos.</p><div class="grid"><section class="card"><span class="tag">Router público</span><h2>MCP completo</h2><p>Entrada principal para herramientas gobernadas de InnerOS.</p><span class="endpoint">https://mcp.pcdoctor.ai/router/mcp</span><span class="endpoint">https://mcp.pcdoctor.ai/.well-known/oauth-protected-resource/router/mcp</span></section><section class="card"><span class="tag">Continuidad cloud</span><h2>MCP Cloud</h2><p>Fallback de coordinación en Vultr si el nodo local no responde.</p><span class="endpoint">https://mcp-cloud.pcdoctor.ai/mcp</span><span class="endpoint">https://mcp-cloud.pcdoctor.ai/router/mcp</span></section><section class="card"><span class="tag">Local Intel 1.4</span><h2>Gateway local</h2><p>Solo accesible desde el host o la red interna autorizada.</p><span class="endpoint">http://127.0.0.1:8250/mcp</span><span class="endpoint">http://127.0.0.1:8252/mcp</span></section></div><div class="note"><b>Seguridad:</b> los endpoints responden 401 sin credenciales válidas. No pegues tokens en el chat, en Notion ni en URLs compartidas. Para configurar un cliente usa el flujo OAuth o el archivo de credenciales protegido del host. Las herramientas destructivas y de shell no se exponen en el plano de continuidad cloud.</div></div></body></html>""",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@app.get("/login", response_class=HTMLResponse)
async def get_login_page(user: str = Depends(get_current_user)):
    if user:
        return RedirectResponse(url="/")
    
    login_html = """
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Iniciar Sesión — Ralphi IA</title>
      <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;600;800&display=swap" rel="stylesheet">
      <style>
        :root {
          --bg: #05070a;
          --surface: rgba(255, 255, 255, 0.03);
          --border: rgba(255, 255, 255, 0.08);
          --accent: #5bd8ff;
          --text: #f1f5f9;
          --muted: #94a3b8;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
          font-family: 'Outfit', sans-serif;
          background-color: var(--bg);
          color: var(--text);
          display: flex;
          flex-direction: column;
          align-items: center;
          justify-content: center;
          min-height: 100vh;
          overflow: hidden;
          position: relative;
        }
        body::before {
          content: "";
          position: absolute;
          width: 420px; height: 420px;
          background: radial-gradient(circle, rgba(91, 216, 255, 0.22) 0%, transparent 70%);
          top: 5%; left: 15%; filter: blur(50px);
          animation: float 12s ease-in-out infinite;
        }
        body::after {
          content: "";
          position: absolute;
          width: 380px; height: 380px;
          background: radial-gradient(circle, rgba(139, 92, 246, 0.18) 0%, transparent 70%);
          bottom: 5%; right: 10%; filter: blur(50px);
          animation: float 14s ease-in-out infinite reverse;
        }
        @keyframes float { 0%,100%{ transform: translate(0,0); } 50%{ transform: translate(12px,-8px); } }
        .splash { text-align: center; margin-bottom: 1.75rem; position: relative; z-index: 10; }
        .splash h1 {
          font-size: 2.4rem; font-weight: 800; letter-spacing: -0.02em; margin: 0;
          background: linear-gradient(92deg, #5bd8ff, #78a8ff, #c4a5ff);
          -webkit-background-clip: text; background-clip: text; color: transparent;
        }
        .splash .tag { color: #5bd8ff; font-size: 1.05rem; margin-top: 0.35rem; font-weight: 600; }
        .splash .ver { display: inline-block; margin-top: 0.65rem; font-size: 0.72rem; font-weight: 700;
          letter-spacing: 0.12em; padding: 5px 12px; border-radius: 999px;
          border: 1px solid rgba(91,216,255,.35); color: #5bd8ff; background: rgba(91,216,255,.08); }
        .container {
          background: var(--surface);
          border: 1px solid var(--border);
          padding: 2.5rem;
          border-radius: 20px;
          width: 100%;
          max-width: 420px;
          backdrop-filter: blur(20px);
          -webkit-backdrop-filter: blur(20px);
          box-shadow: 0 10px 40px rgba(0, 0, 0, 0.5);
          position: relative;
          z-index: 10;
        }
        h2 { font-size: 1.8rem; margin-bottom: 0.5rem; font-weight: 700; text-align: center; }
        p.subtitle { color: var(--muted); text-align: center; font-size: 0.88rem; margin-bottom: 2rem; }
        .form-group { margin-bottom: 1.25rem; display: flex; flex-direction: column; gap: 0.4rem; }
        label { font-size: 0.82rem; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; display: block; margin-bottom: 0.4rem; }
        input {
          width: 100%;
          background: rgba(255, 255, 255, 0.04);
          border: 1px solid var(--border);
          border-radius: 10px;
          padding: 0.8rem 1rem;
          color: #fff;
          font-size: 0.95rem;
          outline: none;
          transition: border-color 0.3s;
        }
        input:focus { border-color: var(--accent); }
        button {
          width: 100%;
          background: linear-gradient(135deg, #24617f, #5bd8ff);
          color: #041018;
          border: none;
          padding: 0.9rem;
          border-radius: 10px;
          font-weight: 700;
          font-size: 1rem;
          cursor: pointer;
          transition: transform 0.2s, box-shadow 0.2s;
          margin-top: 0.5rem;
          box-shadow: 0 4px 15px rgba(139, 92, 246, 0.4);
        }
        button:hover { transform: translateY(-1px); box-shadow: 0 6px 20px rgba(139, 92, 246, 0.5); }
        .toggle-mode { text-align: center; margin-top: 1.5rem; font-size: 0.88rem; color: var(--muted); }
        .toggle-mode a { color: var(--accent); text-decoration: none; font-weight: 600; }
        .toggle-mode a:hover { text-decoration: underline; }
        .hidden { display: none !important; }
      </style>
    </head>
    <body>
      <div class="splash">
        <h1>Ralphi IA</h1>
        <p class="tag">your second brain</p>
        <span class="ver">VERSION 2.0</span>
      </div>
      <div class="container" id="login-box">
        <h2>Iniciar sesión</h2>
        <p class="subtitle">Control Center · ecosistema multi-entidad</p>
        <form action="/api/auth/login" method="POST">
          <div class="form-group">
            <label for="user">Usuario</label>
            <input type="text" id="user" name="username" required placeholder="Ingresa tu usuario">
          </div>
          <div class="form-group">
            <label for="pass">Contraseña</label>
            <input type="password" id="pass" name="password" required placeholder="Ingresa tu contraseña">
          </div>
          <button type="submit">Entrar al Ecosistema</button>
        </form>
        <div style="display:flex;align-items:center;gap:12px;margin:18px 0;color:#94a3b8;font-size:.78rem">
          <span style="height:1px;background:rgba(255,255,255,.12);flex:1"></span>
          <span>o inicia con tu cuenta autorizada</span>
          <span style="height:1px;background:rgba(255,255,255,.12);flex:1"></span>
        </div>
        <a href="/api/auth/google/start" style="display:flex;align-items:center;justify-content:center;gap:10px;width:100%;background:#fff;color:#1f2937;border-radius:10px;padding:.85rem 1rem;font-weight:700;text-decoration:none;box-shadow:0 4px 15px rgba(0,0,0,.22)">
          <span aria-hidden="true" style="font-size:1.1rem">G</span>
          Continuar con Google
        </a>
        <p style="text-align:center;color:#94a3b8;font-size:.76rem;margin-top:14px">
          Acceso administrador autorizado para las dos cuentas de Rafael.
        </p>
      </div>
    </body>
    </html>
    """
    response = HTMLResponse(content=login_html)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/api/auth/google/start")
async def portal_google_start(request: Request):
    """Begin Google login through the existing VoiceOps Google OAuth client."""
    if _voice_auth is None or not _voice_auth.google_oauth_configured():
        raise HTTPException(status_code=503, detail="google_oauth_not_configured")
    portal_base = _portal_base_for_request(request)
    callback_uri = f"{portal_base}/api/auth/google/callback"
    if not _voice_auth.portal_return_allowed(callback_uri):
        raise HTTPException(status_code=503, detail="portal_google_callback_not_allowlisted")

    db = get_db()
    if db is None:
        raise HTTPException(status_code=503, detail="portal_database_unavailable")
    state = secrets.token_urlsafe(32)
    now_utc = datetime.now(timezone.utc)
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    db[PORTAL_LOGIN_STATES_COL].delete_many({"expires_at": {"$lte": now_utc}})
    db[PORTAL_LOGIN_STATES_COL].insert_one(
        {
            "state_hash": state_hash,
            "created_at": now_utc,
            "expires_at": now_utc + timedelta(seconds=600),
        }
    )
    db[PORTAL_LOGIN_STATES_COL].create_index("expires_at", expireAfterSeconds=0)

    voice_start = VOICE_GOOGLE_START_URL
    if not voice_start.startswith("https://"):
        db[PORTAL_LOGIN_STATES_COL].delete_one({"state_hash": state_hash})
        raise HTTPException(status_code=503, detail="voice_google_oauth_requires_https")
    redirect_to_voice = RedirectResponse(
        f"{voice_start}?{urlencode({'portal_return': callback_uri, 'portal_state': state})}",
        status_code=302,
    )
    redirect_to_voice.set_cookie(
        "portal_oauth_state",
        state,
        httponly=True,
        secure=portal_base.startswith("https://"),
        samesite="lax",
        max_age=600,
        path="/api/auth/google",
    )
    redirect_to_voice.headers["Cache-Control"] = "no-store"
    redirect_to_voice.headers["Referrer-Policy"] = "no-referrer"
    return redirect_to_voice


@app.get("/api/auth/google/callback", response_class=HTMLResponse)
async def portal_google_callback_page():
    """The handoff code arrives in the URL fragment, never in server access logs."""
    body = """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Verificando acceso · InnerOS</title><body style="font:16px system-ui;background:#0b1320;color:#eaf3f8;display:grid;place-items:center;min-height:100vh"><main><h1>Verificando acceso...</h1><p id="status">Validando tu cuenta Google con InnerOS.</p></main><script>
    (async()=>{const status=document.getElementById('status');const p=new URLSearchParams(location.hash.slice(1));history.replaceState(null,'',location.pathname);const code=p.get('code')||'',state=p.get('state')||'',error=p.get('error');if(error||!code||!state){status.textContent='No se pudo completar el acceso. Vuelve a intentarlo.';return;}try{const r=await fetch('/api/auth/google/exchange',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({code,state})});const d=await r.json();if(!r.ok||!d.ok)throw new Error(d.detail||'No autorizado');location.replace('/');}catch(e){status.textContent='Acceso no autorizado. Usa una de las dos cuentas Google aprobadas.';}})();
    </script></body></html>"""
    response = HTMLResponse(body, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    return response


@app.post("/api/auth/google/exchange")
async def portal_google_exchange(request: Request):
    """Consume a one-use SSO handoff and issue the local portal session."""
    if _voice_auth is None:
        raise HTTPException(status_code=503, detail="inneros_google_auth_unavailable")
    expected_origin = _portal_base_for_request(request)
    origin = str(request.headers.get("origin") or "").rstrip("/")
    if origin != expected_origin:
        raise HTTPException(status_code=403, detail="portal_origin_not_allowed")
    portal_state = str(request.cookies.get("portal_oauth_state") or "")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid_request") from None
    state = str(payload.get("state") or "")
    code = str(payload.get("code") or "")
    if not state or not code or not secrets.compare_digest(portal_state, state):
        raise HTTPException(status_code=400, detail="invalid_oauth_state")

    db = get_db()
    if db is None:
        raise HTTPException(status_code=503, detail="portal_database_unavailable")
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    state_record = db[PORTAL_LOGIN_STATES_COL].find_one_and_delete(
        {"state_hash": state_hash, "expires_at": {"$gt": datetime.now(timezone.utc)}}
    )
    if not state_record:
        raise HTTPException(status_code=400, detail="expired_oauth_state")

    handoff = _voice_auth.consume_portal_oauth_handoff(code, state)
    if not handoff:
        raise HTTPException(status_code=401, detail="invalid_or_expired_google_handoff")
    email = str(handoff.get("email") or "").strip().lower()
    canonical_username = PORTAL_ADMIN_EMAIL_TO_USERNAME.get(email)
    if not canonical_username or str(handoff.get("username") or "").lower() != canonical_username:
        raise HTTPException(status_code=403, detail="google_identity_not_authorized")

    random_password = secrets.token_urlsafe(48)
    password_hash = (
        _inneros_oauth_store.hash_password(random_password)
        if _inneros_oauth_store is not None
        else hashlib.sha256(random_password.encode("utf-8")).hexdigest()
    )
    user_patch = {
        "role": "admin",
        "oauth_enabled": True,
        "google_email": email,
        "google_sub": str(handoff.get("google_sub") or ""),
        "display_name": str(handoff.get("display_name") or canonical_username),
        "auth_provider": "google",
        "last_google_login_at": datetime.now(timezone.utc),
    }
    db.users.update_one(
        {"username": canonical_username},
        {
            "$set": user_patch,
            "$setOnInsert": {
                "username": canonical_username,
                "password_hash": password_hash,
                "local_auth_enabled": False,
            },
            "$addToSet": {"auth_providers": "google"},
        },
        upsert=True,
    )
    response = JSONResponse({"ok": True, "user": canonical_username})
    _set_portal_session(
        db,
        canonical_username,
        response,
        request=request,
        auth_provider="google",
        google_email=email,
    )
    response.delete_cookie("portal_oauth_state", path="/api/auth/google")
    response.headers["Cache-Control"] = "no-store"
    return response

@app.post("/api/auth/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    db = get_db()
    if db is not None:
        try:
            user = db.users.find_one({"username": username})
            if _inneros_oauth_store is not None:
                valid_password = bool(user) and _inneros_oauth_store.verify_and_upgrade_password(user, password, db)
            else:
                valid_password = bool(user) and hashlib.sha256(password.encode()).hexdigest() == user.get("password_hash")
            if user and valid_password:
                response = RedirectResponse(url="/", status_code=303)
                _set_portal_session(
                    db,
                    str(user.get("username") or username),
                    response,
                    request=request,
                    auth_provider="local",
                    google_email=user.get("google_email"),
                )
                return response
            else:
                return HTMLResponse(content="<h3>Usuario o contraseña incorrectos. <a href='/login'>Intentar de nuevo</a></h3>", status_code=401)
        except Exception as e:
            return HTMLResponse(content=f"<h3>Error: {e}</h3>", status_code=500)
    return HTMLResponse(content="<h3>Sin conexión a DB.</h3>", status_code=500)

@app.post("/api/auth/register")
async def register():
    raise HTTPException(status_code=403, detail="public_registration_disabled_use_inneros_onboarding")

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


@app.middleware("http")
async def portal_security_headers(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.cookies.get("session_token"):
        try:
            expected_origin = _portal_base_for_request(request)
        except HTTPException:
            return JSONResponse({"detail": "portal_origin_not_allowed"}, status_code=403)
        if not _same_origin_request(request, expected_origin):
            logging.warning(
                "portal_csrf_rejected path=%s method=%s host=%r origin=%r sec_fetch_site=%r referer=%r",
                request.url.path,
                request.method,
                request.headers.get("host"),
                request.headers.get("origin"),
                request.headers.get("sec-fetch-site"),
                request.headers.get("referer"),
            )
            return JSONResponse({"detail": "csrf_origin_check_failed"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    forwarded_proto = str(request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    if request.url.scheme == "https" or forwarded_proto == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path.startswith("/api/auth/google"):
        response.headers["Cache-Control"] = "no-store"
    return response

@app.get("/services.json")
async def get_services(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    response = JSONResponse(content=load_services_config())
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response

@app.get("/api/portal/overview")
async def portal_overview(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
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
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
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
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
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
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    return JSONResponse(content=portal_bridge.system_resources())


@app.get("/api/ports/registry")
async def api_ports_registry(
    user: str = Depends(get_current_user),
    operational_only: bool = True,
    all_ports: bool = False,
):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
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
        if _inneros_oauth_store is None:
            raise HTTPException(status_code=503, detail="secure_password_store_unavailable")
        patch["password_hash"] = _inneros_oauth_store.hash_password(str(password))
    db.users.update_one({"username": username}, {"$set": patch, "$setOnInsert": {"username": username}}, upsert=True)
    return JSONResponse(content={"ok": True, "user": {"username": username, **patch}})


@app.get("/api/ops/summary")
async def api_ops_summary(user: str = Depends(get_current_user)):
    if not user:
        raise HTTPException(status_code=401, detail="No autorizado")
    if not is_admin_user(user):
        raise HTTPException(status_code=403, detail="Solo administrador autorizado")
    return JSONResponse(content=portal_bridge.ops_overview_payload())
