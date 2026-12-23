"""Role-aware InnerOS home catalog. Server-side filtering; no secrets."""
from __future__ import annotations

LEVELS = {"viewer": 0, "user": 1, "tech": 2, "admin": 3}
ADMIN_EMAIL_TO_USERNAME = {
    "rlopez@innerchispa.us": "rlopez",
    "rafagye@gmail.com": "rafagye",
}
SECTIONS = [
    {"id": "accounting", "title": "Contabilidad", "subtitle": "Módulos contables del ecosistema InnerOS.", "items": [
        {"id": "pcdoctor-accounting", "title": "Contabilidad PC Doctor", "desc": "ERPNext Ecuador · plan NIIF, maestros sincronizados y documentos piloto en borrador. Acceso web protegido en configuración.", "url": "/accounting/pcdoctor", "action": "Ver estado del módulo", "icon": "▤", "min": "admin", "badge": "ERPNext · Intel 1.4"},
        {"id": "urbanization-accounting", "title": "Urbanizaciones y condominios", "desc": "ERPClaw ligero · alícuotas, pagos, autorizaciones, reservas y gastos. Instalación AMD/nube pendiente.", "url": "/accounting/urbanizations", "action": "Ver plan del módulo", "icon": "⌂", "min": "admin", "badge": "ERPClaw · pendiente"},
    ]},
    {"id": "create", "title": "Crear", "subtitle": "Video, diseño, web y contenido.", "items": [
        {"id": "video", "title": "Crear un video", "desc": "Guiones, escenas, voces, subtítulos y composición.", "url": "https://studio-privado.creatorcore.ai/", "action": "Abrir CreatorCore Studio", "icon": "▶", "min": "user", "badge": "CreatorCore"},
        {"id": "design", "title": "Diseñar imágenes", "desc": "Imágenes, afiches e ilustraciones para tu marca.", "url": "https://studio-privado.creatorcore.ai/", "action": "Ir a diseño", "icon": "✦", "min": "user", "badge": "CreatorCore"},
        {"id": "editor", "title": "Editar video", "desc": "Editor privado del estudio audiovisual.", "url": "https://editor-privado.creatorcore.ai/", "action": "Abrir editor", "icon": "✂", "min": "user", "badge": "CreatorCore"},
        {"id": "webbuilder", "title": "Crear una web", "desc": "Constructor web y previsualización de aplicaciones.", "url": "https://web-privado.creatorcore.ai/", "action": "Abrir Web Builder", "icon": "◇", "min": "user", "badge": "CreatorCore"},
        {"id": "files", "title": "Archivos y documentos", "desc": "Archivos privados del ecosistema y documentos de trabajo.", "url": "https://archivos.pcdoctor.ai/", "action": "Abrir archivos", "icon": "▤", "min": "user", "badge": "Privado"},
    ]},
    {"id": "work", "title": "Trabajar con IA", "subtitle": "Pide con tus palabras o entra al entorno técnico.", "items": [
        {"id": "assistant", "title": "Asistente InnerOS", "desc": "Escribe lo que necesitas y Qwen local te responde y usa herramientas.", "url": "https://devstudio.pcdoctor.ai/panel", "action": "Hablar con InnerOS", "icon": "✧", "min": "user", "badge": "Qwen local"},
        {"id": "devstudio", "title": "Development Studio", "desc": "Programa con Qwen, terminal, archivos, Git y herramientas MCP.", "url": "https://devstudio.pcdoctor.ai/", "action": "Abrir OpenCode", "icon": "⌘", "min": "tech", "badge": "Técnico"},
        {"id": "ops", "title": "Operación y tareas", "desc": "LiveOps, Evolution y seguimiento operativo.", "url": "https://liveops.pcdoctor.ai/", "action": "Abrir LiveOps", "icon": "◈", "min": "tech", "badge": "Operación"},
    ]},
    {"id": "servers", "title": "Servidores y administración", "subtitle": "Solo owner y administradores autorizados.", "items": [
        {"id": "classic", "title": "Panel clásico completo", "desc": "Accesos originales de configuración, servicios, usuarios, OAuth y operación.", "url": "/clasico", "action": "Abrir panel clásico", "icon": "▦", "min": "admin", "badge": "Intel 1.4"},
        {"id": "guardian", "title": "Infrastructure Guardian", "desc": "Observabilidad y protección de infraestructura publicada.", "url": "https://guardian.creatorcore.ai/", "action": "Abrir Guardian", "icon": "◉", "min": "admin", "badge": "Publicado"},
        {"id": "mcp", "title": "Ralfi MCP", "desc": "Puerta de herramientas para agentes autorizados.", "url": "https://mcp.pcdoctor.ai/", "action": "Abrir MCP", "icon": "⇄", "min": "admin", "badge": "Avanzado"},
    ]},
    {"id": "ecosystem", "title": "Ecosistema", "subtitle": "Páginas públicas de InnerChispa.", "items": [
        {"id": "innerchispa", "title": "InnerChispa", "desc": "Tecnología con propósito.", "url": "https://www.innerchispa.us/", "action": "Visitar", "icon": "✺", "min": "viewer", "badge": "Público"},
        {"id": "lab", "title": "Living Systems Lab", "desc": "Demos, evidencia y laboratorio vivo.", "url": "https://lab.pcdoctor.ai/", "action": "Explorar", "icon": "◎", "min": "viewer", "badge": "Público"},
        {"id": "creatorcore", "title": "CreatorCore", "desc": "Aplicaciones, IA e InnerOS.", "url": "https://creatorcore.ai/", "action": "Visitar", "icon": "◈", "min": "viewer", "badge": "Público"},
    ]},
]

def level_for(record: dict | None, username: str) -> str:
    uname=(username or "").lower(); role=str((record or {}).get("role") or "").lower()
    email=str((record or {}).get("google_email") or "").strip().lower()
    canonical=ADMIN_EMAIL_TO_USERNAME.get(email)
    if role=="admin" and canonical==uname: return "admin"
    if role in {"tech","developer","operador"}: return "tech"
    if role in {"user","creator","creador","member"}: return "user"
    return "viewer"

def catalog_for(record: dict | None, username: str) -> dict:
    level=level_for(record,username); rank=LEVELS[level]; sections=[]
    for sec in SECTIONS:
        items=[{k:v for k,v in item.items() if k!="min"} for item in sec["items"] if rank>=LEVELS[item["min"]]]
        if items: sections.append({"id":sec["id"],"title":sec["title"],"subtitle":sec["subtitle"],"items":items})
    return {"ok":True,"user":{"username":username,"role":(record or {}).get("role") or level,"level":level},"sections":sections}
