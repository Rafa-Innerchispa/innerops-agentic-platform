"""Páginas legales y de ayuda (InnerAuth / RalfiIA) — mismo skin que oauth_ui."""

from __future__ import annotations

from raphiia_openai.oauth_ui import (
    BRAND_LOGO_URL,
    LEGAL_HELP_URL,
    LEGAL_PRIVACY_URL,
    LEGAL_TERMS_URL,
    _SOBER_CSS,
    _brand_logo,
    _page_footer,
)

_LEGAL_PROSE_CSS = """
    .legal-shell { max-width: 720px; }
    .legal-card { padding: 0 0 32px; }
    .legal-body {
      padding: 12px 40px 8px;
      color: #c4c7c5;
      font-size: 0.9375rem;
      line-height: 1.65;
    }
    .legal-body h2 {
      margin: 28px 0 10px;
      font-size: 1.125rem;
      font-weight: 500;
      color: #e8eaed;
    }
    .legal-body p { margin: 0 0 14px; }
    .legal-body ul { margin: 0 0 14px; padding-left: 1.25rem; }
    .legal-body li { margin-bottom: 6px; }
    .legal-body a { color: #8ab4f8; text-decoration: none; }
    .legal-body a:hover { text-decoration: underline; }
    .legal-meta {
      margin: 0 40px 20px;
      font-size: 0.8125rem;
      color: #9aa0a6;
    }
    .legal-nav {
      margin: 16px 40px 0;
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 0.8125rem;
    }
    .legal-nav a { color: #8ab4f8; text-decoration: none; }
"""


def _legal_page(title: str, subtitle: str, body_html: str) -> str:
    brand = _brand_logo(hero=True)
    footer = _page_footer()
    return f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} — InnerAuth</title>
  <style>{_SOBER_CSS}{_LEGAL_PROSE_CSS}</style>
</head>
<body>
  <div class="shell legal-shell">
    <div class="card legal-card">
      <div class="card-header">
        {_brand_logo()}
        <span><strong>InnerAuth</strong> · {subtitle}</span>
      </div>
      <div class="legal-meta">Última actualización: noviembre 2026 · PC Doctor / InnerOS</div>
      <div class="legal-nav">
        <a href="{LEGAL_HELP_URL}">Ayuda</a>
        <a href="{LEGAL_PRIVACY_URL}">Privacidad</a>
        <a href="{LEGAL_TERMS_URL}">Condiciones</a>
        <a href="/">Inicio OAuth</a>
      </div>
      <div class="legal-body">
        {brand}
        <h1 style="margin:16px 0 8px;font-size:1.75rem;font-weight:400;color:#e8eaed">{title}</h1>
        {body_html}
      </div>
    </div>
  </div>
  {footer}
</body>
</html>"""


def privacy_page_html() -> str:
    body = """
        <p>
          Esta política describe cómo <strong>InnerAuth</strong> y el ecosistema
          <strong>RalfiIA</strong> (operados bajo PC Doctor / InnerOS) tratan la
          información cuando inicias sesión, autorizas clientes OAuth o usas el portal.
        </p>
        <h2>Responsable</h2>
        <p>
          Infraestructura de identidad alojada por el titular del dominio
          <a href="https://pcdoctor.ai">pcdoctor.ai</a> (despliegue self-hosted en red privada
          o túnel autenticado). Para consultas de privacidad:
          <a href="mailto:privacidad@pcdoctor.ai">privacidad@pcdoctor.ai</a>.
        </p>
        <h2>Datos que recopilamos</h2>
        <ul>
          <li>Identificadores de cuenta: nombre de usuario, nombre para mostrar y correo asociado si existe.</li>
          <li>Credenciales: contraseña almacenada con hash; no conservamos la contraseña en texto plano.</li>
          <li>Sesión SSO: cookie <code>inneros_sso_session</code> y registros de sesión en base de datos.</li>
          <li>OAuth: identificadores de cliente, códigos de autorización, tokens de acceso/actualización y ámbitos concedidos.</li>
          <li>Metadatos técnicos: dirección IP, agente de usuario y marcas de tiempo en registros de auditoría del servidor.</li>
        </ul>
        <h2>Finalidad</h2>
        <p>
          Autenticación única, autorización de aplicaciones MCP y del portal RalfiIA, prevención de abuso
          y cumplimiento de políticas de acceso por rol.
        </p>
        <h2>Conservación</h2>
        <p>
          Las sesiones SSO expiran según la configuración del servidor (TTL de sesión). Los tokens OAuth
          caducan según su tipo. Los registros de auditoría se conservan el tiempo necesario para operación
          y diagnóstico, salvo obligación legal distinta.
        </p>
        <h2>Compartición</h2>
        <p>
          No vendemos datos personales. Solo se comparten con el cliente OAuth que tú autorizas explícitamente
          (p. ej. MCP en <code>mcp.pcdoctor.ai</code>) dentro de los ámbitos aprobados.
        </p>
        <h2>Tus derechos</h2>
        <p>
          Puedes solicitar acceso, corrección o eliminación de tu cuenta contactando al administrador.
          Revocar acceso de un cliente implica cerrar la aplicación autorizada o invalidar tokens desde el panel.
        </p>
        <h2>Seguridad</h2>
        <p>
          Uso de HTTPS, PKCE S256 en flujos de autorización, cookies HttpOnly en sesión SSO y principio de
          mínimo privilegio en ámbitos por rol.
        </p>
    """
    return _legal_page("Política de privacidad", "Privacidad", body)


def terms_page_html() -> str:
    body = """
        <p>
          Al usar InnerAuth, el portal RalfiIA o cualquier cliente registrado contra este
          servidor OAuth, aceptas estas condiciones.
        </p>
        <h2>Servicio</h2>
        <p>
          InnerAuth proporciona identidad y tokens para herramientas internas y clientes MCP aprobados.
          El servicio se ofrece en infraestructura privada; puede haber mantenimiento sin aviso previo
          en entornos de laboratorio.
        </p>
        <h2>Cuentas</h2>
        <ul>
          <li>Eres responsable de la confidencialidad de tu contraseña.</li>
          <li>No compartas credenciales ni tokens de acceso con terceros no autorizados.</li>
          <li>El administrador puede suspender cuentas por abuso o violación de política.</li>
        </ul>
        <h2>Uso aceptable</h2>
        <p>
          Prohibido el acceso no autorizado, la ingeniería inversa de medidas de seguridad, el scraping
          automatizado del panel sin permiso y cualquier uso que comprometa la red o datos de otros usuarios.
        </p>
        <h2>Clientes OAuth</h2>
        <p>
          Solo debes autorizar clientes que reconozcas. Al pulsar <em>Continuar</em> en la pantalla de
          autorización, concedes al cliente los ámbitos mostrados en el registro del servidor.
        </p>
        <h2>Limitación de responsabilidad</h2>
        <p>
          El servicio se proporciona &laquo;tal cual&raquo; en entornos self-hosted. El operador no garantiza
          disponibilidad continua en despliegues de desarrollo o prueba.
        </p>
        <h2>Contacto</h2>
        <p>
          Condiciones y soporte:
          <a href="mailto:legal@pcdoctor.ai">legal@pcdoctor.ai</a>.
        </p>
    """
    return _legal_page("Condiciones del servicio", "Condiciones", body)


def help_page_html() -> str:
    body = f"""
        <p>
          Guía breve para usuarios de InnerAuth y el portal RalfiIA.
        </p>
        <h2>Iniciar sesión en OAuth (MCP / ChatGPT / Alexa)</h2>
        <ol>
          <li>La aplicación te redirige a <code>auth.pcdoctor.ai/authorize</code> (o el host configurado).</li>
          <li>Elige tu cuenta si ya hay sesión, o introduce usuario y contraseña.</li>
          <li>Pulsa <strong>Continuar</strong> para emitir el código de autorización al cliente.</li>
        </ol>
        <h2>Portal RalfiIA</h2>
        <p>
          Abre el login del portal, usa las mismas credenciales y gestiona proyectos y agentes desde el panel.
        </p>
        <h2>Problemas frecuentes</h2>
        <ul>
          <li><strong>Credenciales inválidas</strong>: verifica usuario/contraseña o usa &laquo;Usar otra cuenta&raquo;.</li>
          <li><strong>Cliente desconocido</strong>: el <code>client_id</code> no está registrado en este issuer.</li>
          <li><strong>PKCE requerido</strong>: los clientes modernos deben enviar <code>code_challenge_method=S256</code>.</li>
        </ul>
        <h2>Más información</h2>
        <p>
          Metadatos del servidor:
          <a href="/.well-known/oauth-authorization-server">/.well-known/oauth-authorization-server</a>.
          Logo de marca: <a href="{BRAND_LOGO_URL}">{BRAND_LOGO_URL}</a>.
        </p>
        <p>
          Soporte:
          <a href="mailto:soporte@pcdoctor.ai">soporte@pcdoctor.ai</a>.
        </p>
    """
    return _legal_page("Ayuda", "Ayuda", body)


def register_legal_routes(app) -> None:
    from fastapi.responses import HTMLResponse

    @app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    async def privacy_page() -> HTMLResponse:
        return HTMLResponse(content=privacy_page_html())

    @app.get("/terms", response_class=HTMLResponse, include_in_schema=False)
    async def terms_page() -> HTMLResponse:
        return HTMLResponse(content=terms_page_html())

    @app.get("/help", response_class=HTMLResponse, include_in_schema=False)
    async def help_page() -> HTMLResponse:
        return HTMLResponse(content=help_page_html())