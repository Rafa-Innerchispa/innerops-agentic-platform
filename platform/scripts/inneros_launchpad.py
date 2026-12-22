#!/usr/bin/env python3
"""InnerOS Development Studio — panel principal de accesos oficiales.

Diseño sobrio basado en los tokens visuales del Control Center existente.
Solo enlaces públicos: sin credenciales, cookies, secretos ni IPs internas.
"""
from __future__ import annotations
import html, json, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.getenv("INNEROS_LAUNCHPAD_HOST", "127.0.0.1")
PORT = int(os.getenv("INNEROS_LAUNCHPAD_PORT", "8798"))
SECTIONS = [
    ("Trabajo diario", "Abre tu entorno, opera y crea.", [
        ("InnerOS Development Studio", "Programa con Qwen local, terminal, archivos, Git y herramientas MCP desde una sola sesión.", "https://devstudio.pcdoctor.ai", "Entorno", True, ["Qwen local", "Terminal", "Git", "MCP 25"]),
        ("InnerOS Control Center", "Tareas, coordinación y estado operativo de InnerOS.", "https://inneros.creatorcore.ai", "Privado", False, []),
        ("CreatorCore Studio", "Diseño, imágenes, voz, video y proyectos creativos.", "https://studio-privado.creatorcore.ai", "Privado", False, []),
        ("Editor privado", "Edición del estudio CreatorCore.", "https://editor-privado.creatorcore.ai", "Privado", False, []),
        ("Web Builder privado", "Construcción y previsualización de aplicaciones web.", "https://web-privado.creatorcore.ai", "Privado", False, []),
    ]),
    ("Crear y operar", "Herramientas del ecosistema para contenido, operación y archivos.", [
        ("Archivos", "Documentos y archivos privados del ecosistema.", "https://archivos.pcdoctor.ai", "Privado", False, []),
        ("Editorial", "Contenido editorial y publicaciones.", "https://editorial.creatorcore.ai", "Privado", False, []),
        ("LiveOps", "Operación y seguimiento en vivo.", "https://liveops.pcdoctor.ai", "Privado", False, []),
        ("Evolution", "Observatorio de evolución y resiliencia.", "https://evolution.pcdoctor.ai", "Privado", False, []),
        ("OpportunityOps", "Oportunidades, propuestas y operación comercial.", "https://opportunity.pcdoctor.ai", "Privado", False, []),
        ("Ralfi MCP", "Puerta de herramientas para agentes autorizados.", "https://mcp.pcdoctor.ai", "Desarrollo", False, []),
    ]),
    ("Ecosistema", "Conoce, explora y vuelve a las páginas públicas.", [
        ("InnerChispa", "Tecnología con propósito: sitio principal.", "https://www.innerchispa.us/", "Público", False, []),
        ("Living Systems Lab", "Demos, evidencia y laboratorio vivo de InnerChispa.", "https://lab.pcdoctor.ai/", "Público", False, []),
        ("InnerSpark Artificial Life Lab", "Laboratorio de vida artificial e inteligencia.", "https://alife.innerchispa.us/", "Público", False, []),
        ("CreatorCore", "Desarrollo de aplicaciones, IA e InnerOS.", "https://creatorcore.ai/", "Público", False, []),
        ("PC Doctor AI", "IA privada y tecnología conectada.", "https://pcdoctor.ai/", "Público", False, []),
        ("InnerSpark", "IA, conciencia y espiritualidad.", "https://innerspark.live/", "Público", False, []),
    ]),
]
CSS = """
:root{color-scheme:dark;--bg:#090f19;--bg2:#0c1420;--surface:#101a28;--surface2:#0d1622;--line:#1e2d3f;--line2:#2b4056;--text:#edf2f8;--muted:#91a4b8;--dim:#63788d;--teal:#a4e4de;--teal-soft:#a4e4de18;--gold:#e7c27a;--radius:16px;--sans:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:ui-monospace,"SFMono-Regular",Consolas,monospace}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;min-height:100vh;color:var(--text);font:15px/1.55 var(--sans);-webkit-font-smoothing:antialiased;background:radial-gradient(circle at 8% -5%,#173249 0,transparent 34%),radial-gradient(circle at 95% 5%,#1d2a3d 0,transparent 28%),linear-gradient(180deg,var(--bg) 0%,var(--bg2) 100%)}
a{color:inherit;text-decoration:none}.app{display:grid;grid-template-columns:252px minmax(0,1fr);min-height:100vh}
.rail{position:sticky;top:0;height:100vh;padding:28px 20px;border-right:1px solid var(--line);background:#0a121de6;display:flex;flex-direction:column;gap:30px}
.brand{display:flex;align-items:center;gap:12px;padding:0 6px}.mark{width:38px;height:38px;border-radius:11px;border:1px solid #3a5a6b;background:linear-gradient(145deg,#163445,#0e1d2c);display:grid;place-items:center;color:var(--teal);font-size:18px;box-shadow:inset 0 1px 0 #ffffff0d}.brand strong{display:block;font-size:15px;letter-spacing:-.01em}.brand small{display:block;color:var(--dim);font-size:10px;letter-spacing:.14em;text-transform:uppercase;margin-top:1px}
.nav{display:flex;flex-direction:column;gap:4px}.nav-label{padding:0 10px 8px;color:var(--dim);font-size:10px;letter-spacing:.16em;text-transform:uppercase;font-weight:700}.nav a{display:flex;align-items:center;gap:10px;padding:10px 11px;border-radius:10px;color:var(--muted);font-size:14px;border:1px solid transparent;transition:.16s}.nav a:hover{color:var(--text);background:#111d2c;border-color:var(--line)}.nav a .n{font:11px var(--mono);color:var(--dim);width:18px}.nav a .ico{width:17px;text-align:center;color:var(--teal);opacity:.85}
.rail-foot{margin-top:auto;border:1px solid var(--line);background:#0d1724cc;border-radius:13px;padding:14px}.status{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)}.dot{width:7px;height:7px;border-radius:50%;background:var(--teal);box-shadow:0 0 0 4px #a4e4de18}.rail-foot p{margin:8px 0 0;color:var(--dim);font-size:11px;line-height:1.5}
.main{padding:26px 38px 48px;max-width:1360px;width:100%}.topline{display:flex;align-items:center;justify-content:space-between;gap:18px;padding-bottom:22px;border-bottom:1px solid var(--line)}.crumbs{display:flex;align-items:center;gap:8px;color:var(--dim);font-size:12px;letter-spacing:.04em}.crumbs b{color:var(--muted);font-weight:500}.actions{display:flex;align-items:center;gap:10px}.btn{display:inline-flex;align-items:center;gap:8px;padding:10px 15px;border-radius:10px;border:1px solid var(--line2);color:var(--muted);font-size:13px;font-weight:600;background:#0d1725;transition:.16s}.btn:hover{color:var(--text);border-color:#4b7188}.btn.primary{background:var(--teal);color:#071a1c;border-color:var(--teal);box-shadow:0 6px 24px #a4e4de1c}.btn.primary:hover{filter:brightness(1.06)}
.intro{padding:46px 0 34px;max-width:850px}.eyebrow{display:flex;align-items:center;gap:9px;color:var(--teal);font-size:11px;font-weight:700;letter-spacing:.17em;text-transform:uppercase}.eyebrow:before{content:"";width:20px;height:1px;background:var(--teal);opacity:.7}.intro h1{margin:14px 0 14px;font-size:clamp(34px,4.5vw,54px);line-height:1.06;letter-spacing:-.035em;font-weight:650}.intro h1 em{font-style:normal;color:var(--gold);font-weight:550}.intro p{margin:0;max-width:650px;color:var(--muted);font-size:17px;line-height:1.65}.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:22px}.chip{font:11px var(--mono);color:var(--muted);border:1px solid var(--line);background:#0c1623;padding:6px 10px;border-radius:999px}.chip b{color:var(--teal);font-weight:500}
section{padding:24px 0 8px}.section-head{display:flex;align-items:flex-end;justify-content:space-between;gap:24px;margin-bottom:16px}.section-head h2{margin:0;font-size:20px;letter-spacing:-.02em;font-weight:620}.section-head p{margin:0;color:var(--dim);font-size:13px;text-align:right}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px}
.card{position:relative;display:flex;flex-direction:column;min-height:170px;padding:21px 21px 19px;border:1px solid var(--line);border-radius:var(--radius);background:linear-gradient(160deg,#111d2ed9,#0c1522d9);transition:transform .17s ease,border-color .17s ease,background .17s ease}.card:hover{transform:translateY(-2px);border-color:#3e6479;background:linear-gradient(160deg,#132337,#0d1725)}.card.feature{grid-column:span 2;min-height:205px;border-color:#2d5562;background:radial-gradient(circle at 88% 0%,#1a465233 0,transparent 42%),linear-gradient(155deg,#11263a,#0c1725)}.card.feature:hover{border-color:#4d8b93}
.card-top{display:flex;align-items:center;justify-content:space-between;gap:12px}.badge{font:10px var(--mono);letter-spacing:.09em;text-transform:uppercase;color:var(--teal);background:var(--teal-soft);border:1px solid #a4e4de2b;padding:4px 8px;border-radius:999px}.card:not(.feature) .badge{color:var(--muted);background:#0c1623;border-color:var(--line)}.num{font:11px var(--mono);color:var(--dim)}.card h3{margin:17px 0 7px;font-size:17px;line-height:1.3;letter-spacing:-.01em;font-weight:600}.card.feature h3{font-size:23px;margin-top:20px;letter-spacing:-.025em}.card p{margin:0;color:var(--muted);font-size:13.5px;line-height:1.58;flex:1;max-width:540px}.tags{display:flex;flex-wrap:wrap;gap:6px;margin:14px 0 0}.tags span{font:10px var(--mono);color:#b8d8df;background:#0b1a26;border:1px solid #294354;padding:4px 8px;border-radius:6px}.open{display:flex;align-items:center;gap:7px;margin-top:18px;color:var(--teal);font-size:12.5px;font-weight:650;letter-spacing:.01em}.open .arrow{transition:transform .16s}.card:hover .open .arrow{transform:translate(2px,-2px)}
.eco-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;background:var(--line)}.eco{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:17px 19px;background:#0d1623;transition:.15s}.eco:hover{background:#122031}.eco strong{display:block;font-size:14px;font-weight:580}.eco small{display:block;color:var(--dim);font-size:12px;margin-top:2px;line-height:1.45}.eco .go{color:var(--teal);font-size:15px;opacity:.8}
footer{margin-top:44px;padding-top:22px;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:18px;flex-wrap:wrap;color:var(--dim);font-size:12px}footer b{color:var(--muted);font-weight:500}footer a{color:var(--teal)}
@media(max-width:1050px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.card.feature{grid-column:span 2}.eco-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:780px){.app{display:block}.rail{position:static;height:auto;border-right:0;border-bottom:1px solid var(--line);padding:18px 20px;gap:16px}.nav{flex-direction:row;overflow-x:auto;padding-bottom:2px}.nav-label,.rail-foot{display:none}.nav a{white-space:nowrap}.main{padding:20px}.topline{padding-bottom:16px}.intro{padding:32px 0 24px}.actions .btn:not(.primary){display:none}.section-head{display:block}.section-head p{text-align:left;margin-top:3px}}
@media(max-width:560px){.grid,.eco-grid{grid-template-columns:1fr}.card.feature{grid-column:span 1}.intro h1{font-size:36px}}
"""
def _card(item: tuple, idx: int) -> str:
    title, desc, url, badge, primary, tags = item
    cls = "card feature" if primary else "card"
    tag_html = f'<div class="tags">{"".join(f"<span>{html.escape(t)}</span>" for t in tags)}</div>' if tags else ""
    return f'<a class="{cls}" href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer"><div class="card-top"><span class="badge">{html.escape(badge)}</span><span class="num">{idx:02d}</span></div><h3>{html.escape(title)}</h3><p>{html.escape(desc)}</p>{tag_html}<span class="open">{"Abrir entorno" if primary else "Abrir enlace"} <span class="arrow" aria-hidden="true">↗</span></span></a>'

def render() -> bytes:
    blocks=[]; counter=1
    for si,(title,sub,items) in enumerate(SECTIONS):
        if si==2:
            cards="".join(f'<a class="eco" href="{html.escape(i[2],quote=True)}" target="_blank" rel="noopener noreferrer"><span><strong>{html.escape(i[0])}</strong><small>{html.escape(i[1])}</small></span><span class="go" aria-hidden="true">↗</span></a>' for i in items)
            body=f'<div class="eco-grid">{cards}</div>'
        else:
            cards=[]
            for i in items:
                cards.append(_card(i,counter)); counter+=1
            body=f'<div class="grid">{"".join(cards)}</div>'
        blocks.append(f'<section id="s{si+1}"><div class="section-head"><h2>{html.escape(title)}</h2><p>{html.escape(sub)}</p></div>{body}</section>')
    doc = '''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#090f19"><title>Panel · InnerOS Development Studio</title><meta name="description" content="Panel principal de InnerOS Development Studio: accesos oficiales a desarrollo, CreatorCore, operación, laboratorios y ecosistema InnerChispa."><style>'''+CSS+'''</style></head><body><div class="app"><aside class="rail"><a class="brand" href="/panel"><span class="mark">✦</span><span><strong>InnerOS</strong><small>Development Studio</small></span></a><nav class="nav" aria-label="Secciones del panel"><div class="nav-label">Navegación</div><a href="#s1"><span class="n">01</span><span class="ico">◈</span>Trabajo diario</a><a href="#s2"><span class="n">02</span><span class="ico">◇</span>Crear y operar</a><a href="#s3"><span class="n">03</span><span class="ico">○</span>Ecosistema</a></nav><div class="rail-foot"><div class="status"><span class="dot"></span>Entorno privado activo</div><p>Acceso local-first con Qwen en AMD, herramientas MCP y sesión InnerOS.</p></div></aside><main class="main"><header class="topline"><div class="crumbs"><span>InnerOS</span><span>/</span><b>Development Studio</b><span>/</span><b>Panel</b></div><div class="actions"><a class="btn" href="/__inneros/whoami">Cuenta</a><a class="btn primary" href="/">Abrir OpenCode <span aria-hidden="true">↗</span></a></div></header><div class="intro"><div class="eyebrow">Panel principal</div><h1>Tu entorno de trabajo,<br><em>sin ruido.</em></h1><p>Desarrollo, creación y operación del ecosistema InnerChispa en un solo lugar. Elige a dónde quieres entrar; cada servicio mantiene su propia seguridad.</p><div class="chips"><span class="chip"><b>Qwen</b> local AMD</span><span class="chip"><b>MCP</b> 25 herramientas</span><span class="chip"><b>SSO</b> InnerOS</span><span class="chip"><b>Cloudflare</b> HTTPS privado</span></div></div>'''+''.join(blocks)+'''<footer><span><b>InnerOS Development Studio</b> · InnerChispa LLC</span><span>Los accesos privados requieren tu cuenta autorizada. <a href="https://www.innerchispa.us/" target="_blank" rel="noopener noreferrer">innerchispa.us ↗</a></span></footer></main></div></body></html>'''
    return doc.encode("utf-8")

class Handler(BaseHTTPRequestHandler):
    server_version="InnerOSLaunchpad/2.0"
    def log_message(self,fmt,*args): return
    def _send(self,status,body,ctype):
        self.send_response(status); self.send_header("Content-Type",ctype); self.send_header("Content-Length",str(len(body))); self.send_header("X-Content-Type-Options","nosniff"); self.send_header("X-Frame-Options","DENY"); self.send_header("Referrer-Policy","no-referrer"); self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"); self.send_header("Cache-Control","no-store"); self.end_headers()
        if self.command!="HEAD": self.wfile.write(body)
    def do_GET(self):
        path=self.path.split("?",1)[0]
        if path in {"/","/index.html"}: self._send(200,render(),"text/html; charset=utf-8")
        elif path=="/healthz": self._send(200,json.dumps({"ok":True,"service":"inneros-launchpad","version":"2.0","sections":len(SECTIONS),"links":sum(len(x[2]) for x in SECTIONS)}).encode(),"application/json")
        elif path=="/links.json": self._send(200,json.dumps([{"section":t,"links":[{"name":i[0],"description":i[1],"url":i[2],"badge":i[3]} for i in items]} for t,_,items in SECTIONS],ensure_ascii=False).encode("utf-8"),"application/json; charset=utf-8")
        else: self._send(404,b'{"ok":false,"error":"not_found"}',"application/json")
    def do_HEAD(self): self.do_GET()

def main()->int:
    server=ThreadingHTTPServer((HOST,PORT),Handler); print(json.dumps({"ok":True,"service":"inneros-launchpad","version":"2.0","listen":f"http://{HOST}:{PORT}","links":sum(len(x[2]) for x in SECTIONS)}),flush=True); server.serve_forever()
if __name__=="__main__": raise SystemExit(main())
