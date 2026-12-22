#!/usr/bin/env python3
"""InnerOS Launchpad: public, read-only directory of official access links.

No credentials, cookies, internal IPs or secrets are served here. Private apps
keep their own authentication. Bound to loopback; published via Cloudflare Tunnel.
"""
from __future__ import annotations
import html
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.getenv("INNEROS_LAUNCHPAD_HOST", "127.0.0.1")
PORT = int(os.getenv("INNEROS_LAUNCHPAD_PORT", "8798"))
SECTIONS = [
    ("Entrar ahora", "Tus accesos principales de trabajo.", [
        ("InnerOS Development Studio", "Programar con Qwen local, terminal, archivos, Git y herramientas MCP.", "https://devstudio.pcdoctor.ai", "Nuevo", True),
        ("InnerOS Control Center", "Panel de control, tareas y coordinación de InnerOS.", "https://inneros.creatorcore.ai", "Privado", False),
        ("CreatorCore Studio", "Diseño, creación audiovisual, imágenes, video y proyectos.", "https://studio-privado.creatorcore.ai", "Privado", False),
        ("Editor privado", "Acceso de edición del estudio CreatorCore.", "https://editor-privado.creatorcore.ai", "Privado", False),
        ("Web Builder privado", "Construcción y previsualización de aplicaciones web.", "https://web-privado.creatorcore.ai", "Privado", False),
    ]),
    ("Crear y operar", "Herramientas del ecosistema para contenido, operación y archivos.", [
        ("Archivos", "Archivos y documentos privados del ecosistema.", "https://archivos.pcdoctor.ai", "Privado", False),
        ("Editorial", "Contenido editorial y publicaciones.", "https://editorial.creatorcore.ai", "Privado", False),
        ("LiveOps", "Operación y seguimiento en vivo.", "https://liveops.pcdoctor.ai", "Privado", False),
        ("Evolution", "Observatorio de evolución y resiliencia.", "https://evolution.pcdoctor.ai", "Privado", False),
        ("OpportunityOps", "Oportunidades, propuestas y operación comercial.", "https://opportunity.pcdoctor.ai", "Privado", False),
        ("Ralfi MCP", "Puerta de herramientas para agentes autorizados.", "https://mcp.pcdoctor.ai", "Desarrolladores", False),
    ]),
    ("Laboratorios y ecosistema", "Conoce, explora y vuelve a las páginas públicas.", [
        ("InnerChispa", "Tecnología con propósito: sitio principal.", "https://www.innerchispa.us/", "Público", False),
        ("Living Systems Lab", "Demos, evidencia y laboratorio vivo de InnerChispa.", "https://lab.pcdoctor.ai/", "Público", False),
        ("InnerSpark Artificial Life Lab", "Laboratorio de vida artificial e inteligencia.", "https://alife.innerchispa.us/", "Público", False),
        ("CreatorCore", "Desarrollo de aplicaciones, IA e InnerOS.", "https://creatorcore.ai/", "Público", False),
        ("PC Doctor AI", "IA privada y tecnología conectada.", "https://pcdoctor.ai/", "Público", False),
        ("InnerSpark", "IA, conciencia y espiritualidad.", "https://innerspark.live/", "Público", False),
    ]),
]

def _card(item: tuple) -> str:
    title, desc, url, badge, primary = item
    cls = "card primary" if primary else "card"
    return f'''<a class="{cls}" href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">
<span class="badge">{html.escape(badge)}</span><h3>{html.escape(title)}</h3><p>{html.escape(desc)}</p><span class="open">Abrir enlace <span aria-hidden="true">↗</span></span></a>'''

def render() -> bytes:
    sections = "".join(f'<section><div class="section-head"><h2>{html.escape(t)}</h2><p>{html.escape(s)}</p></div><div class="grid">{"".join(_card(i) for i in items)}</div></section>' for t,s,items in SECTIONS)
    doc = f'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#08101f"><title>Inicio · InnerChispa / InnerOS</title><meta name="description" content="Accesos oficiales de InnerChispa e InnerOS: Development Studio, CreatorCore, control center, laboratorios y ecosistema."><style>
:root{{color-scheme:dark;--bg:#08101f;--panel:#101b31;--line:#223253;--text:#edf3ff;--muted:#9fb2d4;--accent:#5eead4;--gold:#f6c76b}}*{{box-sizing:border-box}}html{{scroll-behavior:smooth}}body{{margin:0;background:radial-gradient(circle at 8% 0%,#17306a 0,transparent 36%),radial-gradient(circle at 95% 15%,#0d4d49 0,transparent 30%),var(--bg);color:var(--text);font:16px/1.55 Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;min-height:100vh}}.wrap{{width:min(1180px,92vw);margin:0 auto}}.top{{display:flex;align-items:center;justify-content:space-between;padding:24px 0;gap:16px}}.brand{{display:flex;align-items:center;gap:12px;text-decoration:none;color:var(--text);font-weight:800;letter-spacing:.02em}}.spark{{width:34px;height:34px;border-radius:11px;background:linear-gradient(135deg,var(--accent),#3b82f6);display:grid;place-items:center;color:#061621;font-size:20px;box-shadow:0 0 30px #5eead455}}.brand small{{display:block;color:var(--muted);font-weight:500;font-size:11px;letter-spacing:.14em;text-transform:uppercase}}.pill{{border:1px solid var(--line);background:#0c172acc;padding:8px 13px;border-radius:999px;color:var(--muted);font-size:13px;backdrop-filter:blur(8px)}}.hero{{padding:64px 0 34px;max-width:860px}}.eyebrow{{color:var(--accent);text-transform:uppercase;letter-spacing:.16em;font-size:12px;font-weight:800}}.hero h1{{font-size:clamp(38px,6vw,68px);line-height:1.03;margin:14px 0 18px;letter-spacing:-.035em}}.hero h1 em{{font-style:normal;color:var(--gold)}}.hero p{{font-size:clamp(17px,2vw,21px);color:var(--muted);max-width:720px;margin:0}}.notice{{margin:26px 0 8px;padding:15px 18px;border:1px solid #2c426b;background:#0d1a30cc;border-radius:14px;color:#c8d7f2;display:flex;gap:12px;align-items:flex-start}}.notice strong{{color:var(--accent)}}section{{padding:28px 0}}.section-head{{display:flex;align-items:end;justify-content:space-between;gap:24px;margin-bottom:18px}}.section-head h2{{margin:0;font-size:25px;letter-spacing:-.02em}}.section-head p{{margin:0;color:var(--muted);font-size:14px;text-align:right}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:14px}}.card{{position:relative;display:flex;flex-direction:column;min-height:190px;padding:22px;border:1px solid var(--line);border-radius:18px;background:linear-gradient(160deg,#12203acc,#0d172acc);color:var(--text);text-decoration:none;transition:transform .16s ease,border-color .16s ease,box-shadow .16s ease}}.card:hover{{transform:translateY(-3px);border-color:#4d7fb8;box-shadow:0 18px 45px #0007}}.card.primary{{border-color:#2b7f78;background:linear-gradient(155deg,#123247cc,#0d1c32cc);box-shadow:0 0 0 1px #5eead422,0 18px 60px #0b3d5533}}.badge{{align-self:flex-start;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.09em;color:var(--accent);background:#5eead418;border:1px solid #5eead433;padding:4px 9px;border-radius:999px}}.card h3{{margin:16px 0 7px;font-size:19px;line-height:1.25}}.card p{{margin:0 0 20px;color:var(--muted);font-size:14px;flex:1}}.open{{color:var(--accent);font-weight:700;font-size:14px}}.card.primary .open{{color:#8ff7e7}}footer{{margin-top:32px;padding:28px 0 46px;border-top:1px solid var(--line);color:var(--muted);font-size:13px;display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap}}footer a{{color:var(--accent);text-decoration:none}}@media(max-width:640px){{.hero{{padding-top:36px}}.section-head{{display:block}}.section-head p{{text-align:left;margin-top:4px}}.pill{{display:none}}}}
</style></head><body><div class="wrap"><header class="top"><a class="brand" href="/"><span class="spark">✦</span><span>InnerChispa <small>InnerOS · Accesos oficiales</small></span></a><span class="pill">Panel privado de enlaces · sin credenciales almacenadas</span></header><main><div class="hero"><div class="eyebrow">Tu punto de partida</div><h1>Todo lo que necesitas,<br><em>en un solo lugar.</em></h1><p>Entra a Development Studio, CreatorCore, control center, laboratorios y al ecosistema InnerChispa desde aquí. Guarda esta página como tu inicio.</p></div><div class="notice"><span>🔐</span><div><strong>Accesos privados protegidos.</strong> Development Studio te pedirá tu cuenta InnerOS. Los demás servicios privados conservan su propio inicio de sesión. Esta página solo contiene enlaces oficiales, no credenciales ni información interna.</div></div>{sections}</main><footer><span>© 2026 InnerChispa LLC · InnerOS Development Studio</span><span><a href="https://www.innerchispa.us/" target="_blank" rel="noopener noreferrer">innerchispa.us ↗</a> · <a href="https://devstudio.pcdoctor.ai" target="_blank" rel="noopener noreferrer">Abrir Development Studio ↗</a></span></footer></div></body></html>'''
    return doc.encode("utf-8")

class Handler(BaseHTTPRequestHandler):
    server_version = "InnerOSLaunchpad/1.0"
    def log_message(self, fmt, *args):
        return
    def _send(self, status: int, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in {"/", "/index.html"}:
            self._send(200, render(), "text/html; charset=utf-8")
        elif path == "/healthz":
            self._send(200, json.dumps({"ok": True, "service": "inneros-launchpad", "sections": len(SECTIONS), "links": sum(len(x[2]) for x in SECTIONS)}).encode(), "application/json")
        elif path == "/links.json":
            self._send(200, json.dumps([{"section": t, "links": [{"name": i[0], "description": i[1], "url": i[2], "badge": i[3]} for i in items]} for t, _, items in SECTIONS], ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        else:
            self._send(404, b'{"ok":false,"error":"not_found"}', "application/json")
    def do_HEAD(self):
        self.do_GET()

def main() -> int:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(json.dumps({"ok": True, "service": "inneros-launchpad", "listen": f"http://{HOST}:{PORT}", "links": sum(len(x[2]) for x in SECTIONS)}), flush=True)
    server.serve_forever()

if __name__ == "__main__":
    raise SystemExit(main())
