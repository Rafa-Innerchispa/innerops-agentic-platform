"""Plantillas HTML sobrias (estilo Google OAuth) para InnerAuth y RalfiIA."""

from __future__ import annotations

import html
from pathlib import Path

BRAND_LOGO_URL = "/static/branding/innerauth-logo.png"
LEGAL_HELP_URL = "https://pcdoctor.ai/help"
LEGAL_PRIVACY_URL = "https://pcdoctor.ai/privacy"
LEGAL_TERMS_URL = "https://pcdoctor.ai/terms"

# Marcas cubiertas por la misma identidad InnerAuth (MCP / OAuth).
ECOSYSTEM_BRANDS: tuple[tuple[str, str, str], ...] = (
    ("Inner Spark", "Producto digital e innovación", "brand-spark"),
    ("Inner Chispa", "Agentes IA y operaciones", "brand-chispa"),
    ("PC Doctor", "Servicio técnico y negocio", "brand-pcdoctor"),
    ("Creator Core", "Estudio y creación de contenido", "brand-creator"),
)

# Ruta en disco (montada por auth_server / portal en /static).
STATIC_ROOT = Path(__file__).resolve().parent / "static"


def mount_oauth_static(app) -> None:
    """Monta logos y assets bajo /static (auth + portal)."""
    if not STATIC_ROOT.is_dir():
        return
    from fastapi.staticfiles import StaticFiles

    app.mount("/static", StaticFiles(directory=str(STATIC_ROOT)), name="oauth_static")


_SOBER_CSS = """
    :root {
      --page-bg: #0a0b0d;
      --card-bg: #16181c;
      --card-border: #2d3238;
      --text-primary: #e8eaed;
      --text-secondary: #9aa0a6;
      --link: #8ab4f8;
      --input-bg: transparent;
      --input-border: #5f6368;
      --input-focus: #8ab4f8;
      --btn-bg: #1a73e8;
      --btn-hover: #1765cc;
      --divider: #3c4043;
      --error-bg: rgba(242, 139, 130, 0.08);
      --error-text: #f28b82;
      --banner-bg: #2d2e30;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: "Google Sans", Roboto, Arial, sans-serif;
      background:
        radial-gradient(ellipse 80% 50% at 15% -10%, rgba(26, 115, 232, 0.18), transparent 55%),
        radial-gradient(ellipse 70% 45% at 85% 0%, rgba(229, 57, 53, 0.14), transparent 50%),
        radial-gradient(ellipse 60% 40% at 50% 100%, rgba(124, 77, 255, 0.12), transparent 55%),
        var(--page-bg);
      color: var(--text-primary);
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 24px 16px 56px;
    }
    .shell { width: 100%; max-width: 960px; }
    .card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      overflow: hidden;
      position: relative;
      box-shadow: 0 24px 64px rgba(0, 0, 0, 0.45);
    }
    .card::before {
      content: "";
      display: block;
      height: 4px;
      background: linear-gradient(
        90deg,
        #f9a825 0%,
        #e53935 28%,
        #1a73e8 62%,
        #7c4dff 100%
      );
      opacity: 0.95;
    }
    .card-header {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 16px 24px 0;
      font-size: 0.875rem;
      color: var(--text-secondary);
    }
    .card-header strong { color: var(--text-primary); font-weight: 500; }
    .card-body {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0;
      padding: 8px 0 32px;
    }
    @media (max-width: 720px) {
      .card-body { grid-template-columns: 1fr; }
      .col-right { border-left: none !important; border-top: 1px solid var(--divider); padding-top: 24px !important; }
    }
    .col-left {
      padding: 28px 40px 24px 40px;
    }
    .col-right {
      padding: 28px 40px 24px 32px;
      border-left: 1px solid var(--divider);
    }
    .brand-mark {
      width: 40px;
      height: 40px;
      margin-bottom: 16px;
      object-fit: contain;
      display: block;
    }
    .brand-mark.hero {
      width: 48px;
      height: 48px;
    }
    .account-list { margin: 0 0 20px; padding: 0; list-style: none; }
    .account-item {
      display: flex;
      align-items: center;
      gap: 14px;
      padding: 12px 8px;
      border-radius: 4px;
      border: 1px solid transparent;
    }
    .account-item.selected { background: var(--banner-bg); border-color: var(--card-border); }
    .avatar {
      width: 40px;
      height: 40px;
      border-radius: 50%;
      background: #5f6368;
      color: var(--text-primary);
      font-size: 1rem;
      font-weight: 500;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      text-transform: uppercase;
    }
    .account-meta { min-width: 0; }
    .account-meta strong {
      display: block;
      font-size: 0.9375rem;
      font-weight: 500;
      color: var(--text-primary);
    }
    .account-meta span {
      display: block;
      font-size: 0.8125rem;
      color: var(--text-secondary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .account-action {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      margin: 4px 0 16px;
      padding: 8px;
      color: var(--text-primary);
      font-size: 0.875rem;
      text-decoration: none;
      border-radius: 4px;
    }
    .account-action:hover { background: var(--banner-bg); }
    .field.hidden-field { display: none; }
    .col-left h1 {
      margin: 0 0 8px;
      font-size: 2rem;
      font-weight: 400;
      line-height: 1.25;
      letter-spacing: -0.02em;
    }
    .col-left .app-link {
      color: var(--link);
      text-decoration: none;
      font-size: 0.875rem;
    }
    .col-left .app-link:hover { text-decoration: underline; }
    .auth-lead {
      margin: 12px 0 0;
      font-size: 0.9375rem;
      line-height: 1.55;
      color: var(--text-secondary);
      max-width: 22rem;
    }
    .ecosystem {
      margin-top: 28px;
      padding-top: 4px;
    }
    .ecosystem-title {
      margin: 0 0 12px;
      font-size: 0.6875rem;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--text-secondary);
    }
    .ecosystem-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }
    @media (max-width: 420px) {
      .ecosystem-grid { grid-template-columns: 1fr; }
    }
    .brand-chip {
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding: 12px 14px;
      border-radius: 10px;
      border: 1px solid var(--card-border);
      background: rgba(255, 255, 255, 0.03);
      border-left-width: 3px;
    }
    .brand-chip strong {
      font-size: 0.8125rem;
      font-weight: 600;
      color: var(--text-primary);
    }
    .brand-chip span {
      font-size: 0.6875rem;
      line-height: 1.4;
      color: var(--text-secondary);
    }
    .brand-spark { border-left-color: #f9a825; }
    .brand-chispa { border-left-color: #e53935; }
    .brand-pcdoctor { border-left-color: #1a73e8; }
    .brand-creator { border-left-color: #7c4dff; }
    .client-line {
      margin: 20px 0 0;
      font-size: 0.8125rem;
      color: var(--text-secondary);
      line-height: 1.5;
    }
    .client-line strong { color: var(--text-primary); font-weight: 500; }
    .sso-banner {
      margin-bottom: 16px;
      padding: 12px 14px;
      border-radius: 4px;
      background: var(--banner-bg);
      border: 1px solid var(--card-border);
      font-size: 0.875rem;
      color: var(--text-secondary);
    }
    .sso-banner strong { color: var(--text-primary); }
    .error {
      margin: 0 0 16px;
      padding: 10px 12px;
      border-radius: 4px;
      font-size: 0.8125rem;
      color: var(--error-text);
      background: var(--error-bg);
      border: 1px solid rgba(242, 139, 130, 0.25);
    }
    label {
      display: block;
      font-size: 0.75rem;
      font-weight: 500;
      color: var(--text-secondary);
      margin: 0 0 6px;
    }
    .field { margin-bottom: 20px; }
    input[type="text"],
    input[type="password"] {
      width: 100%;
      padding: 11px 14px;
      font-size: 0.9375rem;
      color: var(--text-primary);
      background: var(--input-bg);
      border: 1px solid var(--input-border);
      border-radius: 4px;
      outline: none;
    }
    input:focus {
      border-color: var(--input-focus);
      border-width: 2px;
      padding: 10px 13px;
    }
    .btn-primary {
      margin-top: 8px;
      padding: 10px 24px;
      font-size: 0.875rem;
      font-weight: 500;
      font-family: inherit;
      color: #fff;
      background: var(--btn-bg);
      border: none;
      border-radius: 4px;
      cursor: pointer;
    }
    .btn-primary:hover { background: var(--btn-hover); }
    .btn-block { width: 100%; }
    .fine-print {
      margin-top: 24px;
      font-size: 0.75rem;
      line-height: 1.5;
      color: var(--text-secondary);
    }
    .fine-print a { color: var(--link); text-decoration: none; }
    .fine-print a:hover { text-decoration: underline; }
    .page-footer {
      width: 100%;
      max-width: 960px;
      margin-top: 16px;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 12px;
      font-size: 0.75rem;
      color: var(--text-secondary);
    }
    .page-footer a {
      color: var(--text-secondary);
      text-decoration: none;
      margin-left: 16px;
    }
    .page-footer a:hover { color: var(--link); }
    .landing-copy { font-size: 0.9375rem; line-height: 1.6; color: var(--text-secondary); }
    .landing-copy code {
      font-size: 0.8125rem;
      color: var(--text-primary);
      background: #2d2e30;
      padding: 2px 6px;
      border-radius: 4px;
    }
    .status-pill {
      display: inline-block;
      font-size: 0.6875rem;
      font-weight: 500;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 4px 8px;
      border-radius: 4px;
      border: 1px solid var(--card-border);
      color: var(--text-secondary);
      margin-bottom: 12px;
    }
    .hidden { display: none !important; }
    .toggle-mode {
      margin-top: 20px;
      text-align: center;
      font-size: 0.8125rem;
      color: var(--text-secondary);
    }
    .toggle-mode a { color: var(--link); text-decoration: none; font-weight: 500; }
    .toggle-mode a:hover { text-decoration: underline; }
"""


def _brand_logo(*, hero: bool = False) -> str:
    cls = "brand-mark hero" if hero else "brand-mark"
    alt = "InnerAuth"
    return (
        f'<img class="{cls}" src="{BRAND_LOGO_URL}" width="48" height="48" '
        f'alt="{html.escape(alt)}" decoding="async">'
    )


def _initial(username: str) -> str:
    return html.escape((username or "?")[:1])


def _ecosystem_panel() -> str:
    chips = []
    for name, tagline, css_class in ECOSYSTEM_BRANDS:
        chips.append(
            f'<div class="brand-chip {css_class}">'
            f"<strong>{html.escape(name)}</strong>"
            f"<span>{html.escape(tagline)}</span>"
            "</div>"
        )
    grid = "\n".join(chips)
    return (
        '<div class="ecosystem" aria-label="Servicios autorizados">'
        '<p class="ecosystem-title">Ecosistema autorizado</p>'
        f'<div class="ecosystem-grid">{grid}</div>'
        "</div>"
    )


def _page_footer() -> str:
    return (
        '<footer class="page-footer">'
        '<span>Español (Latinoamérica)</span>'
        "<div>"
        f'<a href="{LEGAL_HELP_URL}" rel="noopener">Ayuda</a>'
        f'<a href="{LEGAL_PRIVACY_URL}" rel="noopener">Privacidad</a>'
        f'<a href="{LEGAL_TERMS_URL}" rel="noopener">Condiciones</a>'
        "</div>"
        "</footer>"
    )


def authorize_form_html(
    params: dict[str, str],
    issuer: str,
    *,
    active_user: str | None = None,
    active_display_name: str | None = None,
    active_email: str | None = None,
    error: str | None = None,
) -> str:
    hidden = "\n".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v or "")}">'
        for k, v in params.items()
    )
    error_html = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    redirect = html.escape(params.get("redirect_uri", "") or "")
    ecosystem = _ecosystem_panel()
    issuer_esc = html.escape(issuer)
    brand_header = _brand_logo()
    brand_hero = _brand_logo(hero=True)
    footer = _page_footer()

    has_session = bool(active_user)
    heading = "Elige una cuenta" if has_session else "Inicia sesión"
    lead = (
        "Una sola identidad segura para MCP, asistentes y aplicaciones del ecosistema."
        if has_session
        else "Accede con tu cuenta InnerAuth. Autoriza el acceso a herramientas y datos de las marcas del grupo."
    )
    display = html.escape(active_display_name or active_user or "")
    email = html.escape(active_email or f"{active_user}@pcdoctor.ai" if active_user else "")

    account_block = ""
    username_field_class = ""
    use_other_link = ""
    if has_session:
        account_block = f"""
          <ul class="account-list" aria-label="Cuentas disponibles">
            <li class="account-item selected">
              <div class="avatar" aria-hidden="true">{_initial(active_user or "")}</div>
              <div class="account-meta">
                <strong>{display}</strong>
                <span>{email}</span>
              </div>
            </li>
          </ul>
        """
        username_field_class = "hidden-field"
        use_other_link = """
          <a href="#" class="account-action" id="use-other-account">
            <span class="avatar" aria-hidden="true" style="width:32px;height:32px;font-size:0.85rem">+</span>
            Usar otra cuenta
          </a>
        """

    return f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Acceder — InnerAuth</title>
  <style>{_SOBER_CSS}</style>
</head>
<body>
  <div class="shell">
    <div class="card">
      <div class="card-header">
        {brand_header}
        <span>Acceder con <strong>InnerAuth</strong></span>
      </div>
      <div class="card-body">
        <div class="col-left">
          {brand_hero}
          <h1>{heading}</h1>
          <p class="auth-lead">{html.escape(lead)}</p>
          <a class="app-link" href="{redirect or issuer_esc}">Volver a la aplicación</a>
          {ecosystem}
        </div>
        <div class="col-right">
          {error_html}
          {account_block}
          {use_other_link}
          <form method="post" action="{issuer_esc}/authorize" id="authorize-form">
            {hidden}
            <div class="field {username_field_class}" id="username-field">
              <label for="username">Usuario</label>
              <input id="username" name="username" type="text" autocomplete="username"
                value="{html.escape(active_user or "")}" required>
            </div>
            <div class="field">
              <label for="password">Contraseña</label>
              <input id="password" name="password" type="password" autocomplete="current-password" required>
            </div>
            <button type="submit" class="btn-primary btn-block">Continuar</button>
          </form>
          <p class="fine-print">
            InnerAuth protege el acceso a Inner Spark, Inner Chispa, PC Doctor y Creator Core.
            Al continuar confirmas que eres tú quien autoriza esta sesión.
            Consulta la <a href="{LEGAL_PRIVACY_URL}" rel="noopener">Política de privacidad</a>
            y las <a href="{LEGAL_TERMS_URL}" rel="noopener">Condiciones del servicio</a>.
          </p>
        </div>
      </div>
    </div>
  </div>
  {footer}
  <script>
    (function () {{
      var other = document.getElementById("use-other-account");
      if (!other) return;
      other.addEventListener("click", function (e) {{
        e.preventDefault();
        var field = document.getElementById("username-field");
        var input = document.getElementById("username");
        if (field) field.classList.remove("hidden-field");
        if (input) {{ input.value = ""; input.focus(); }}
        var list = document.querySelector(".account-list");
        if (list) list.remove();
        other.remove();
        var h1 = document.querySelector(".col-left h1");
        if (h1) h1.textContent = "Inicia sesión";
      }});
    }})();
  </script>
</body>
</html>"""


def landing_page_html(issuer: str) -> str:
    issuer_esc = html.escape(issuer)
    return f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>InnerAuth — OAuth</title>
  <style>{_SOBER_CSS}</style>
</head>
<body>
  <div class="shell">
    <div class="card">
      <div class="card-header">
        {_brand_logo()}
        <span><strong>InnerAuth</strong> · OAuth 2.0 + PKCE</span>
      </div>
      <div class="card-body">
        <div class="col-left">
          {_brand_logo(hero=True)}
          <h1>Gateway de identidad</h1>
          <a class="app-link" href="/.well-known/oauth-authorization-server">Metadatos del servidor</a>
        </div>
        <div class="col-right">
          <span class="status-pill">Operativo</span>
          <p class="landing-copy">
            Punto de emisión para clientes MCP y aplicaciones RalfiIA.
            Los clientes registrados inician el flujo en <code>/authorize</code>.
          </p>
          <p class="landing-copy">Issuer: <code>{issuer_esc}</code></p>
        </div>
      </div>
    </div>
  </div>
  {_page_footer()}
</body>
</html>"""


def portal_login_page_html() -> str:
    """Login / registro del portal Swarm (RalfiIA), mismo lenguaje visual."""
    brand_header = _brand_logo()
    brand_hero = _brand_logo(hero=True)
    footer = _page_footer()
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Iniciar sesión — RalfiIA</title>
  <style>
    {_SOBER_CSS}
    .col-left-stack {{ display: flex; flex-direction: column; }}
  </style>
</head>
<body>
  <div class="shell">
    <div class="card">
      <div class="card-header">
        {brand_header}
        <span>Acceder con <strong>RalfiIA</strong></span>
      </div>
      <div class="card-body">
        <div class="col-left col-left-stack">
          <div id="panel-left-login">
            {brand_hero}
            <h1>Inicia sesión</h1>
            <p class="client-line">Panel de control · ecosistema multi-entidad</p>
          </div>
          <div id="panel-left-register" class="hidden">
            {brand_hero}
            <h1>Crear cuenta</h1>
            <p class="client-line">Registro en este servidor</p>
          </div>
        </div>
        <div class="col-right">
          <div id="login-box">
            <form action="/api/auth/login" method="POST">
              <div class="field">
                <label for="user">Usuario</label>
                <input type="text" id="user" name="username" required autocomplete="username">
              </div>
              <div class="field">
                <label for="pass">Contraseña</label>
                <input type="password" id="pass" name="password" required autocomplete="current-password">
              </div>
              <button type="submit" class="btn-primary btn-block">Continuar</button>
            </form>
            <div class="toggle-mode">
              ¿No tienes cuenta?
              <a href="#" onclick="toggleRegister(true); return false;">Crear cuenta</a>
            </div>
          </div>
          <div id="register-box" class="hidden">
            <form action="/api/auth/register" method="POST">
              <div class="field">
                <label for="reg-user">Usuario</label>
                <input type="text" id="reg-user" name="username" required autocomplete="username">
              </div>
              <div class="field">
                <label for="reg-pass">Contraseña</label>
                <input type="password" id="reg-pass" name="password" required autocomplete="new-password">
              </div>
              <button type="submit" class="btn-primary btn-block">Registrarse</button>
            </form>
            <div class="toggle-mode">
              ¿Ya tienes cuenta?
              <a href="#" onclick="toggleRegister(false); return false;">Iniciar sesión</a>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
  {footer}
  <script>
    function toggleRegister(showRegister) {{
      document.getElementById('login-box').classList.toggle('hidden', showRegister);
      document.getElementById('register-box').classList.toggle('hidden', !showRegister);
      document.getElementById('panel-left-login').classList.toggle('hidden', showRegister);
      document.getElementById('panel-left-register').classList.toggle('hidden', !showRegister);
    }}
  </script>
</body>
</html>"""