"""Plantillas HTML sobrias (estilo Google OAuth) para InnerAuth y RalfiIA."""

from __future__ import annotations

import html


_SOBER_CSS = """
    :root {
      --page-bg: #131314;
      --card-bg: #1e1f20;
      --card-border: #3c4043;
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
      background: var(--page-bg);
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
      border-radius: 8px;
      overflow: hidden;
      position: relative;
    }
    .card::before {
      content: "";
      display: block;
      height: 3px;
      background: var(--link);
      opacity: 0.85;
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
    }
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


def _brand_svg() -> str:
    return (
        '<svg class="brand-mark" viewBox="0 0 48 48" aria-hidden="true" focusable="false">'
        '<circle cx="24" cy="24" r="22" fill="none" stroke="#8ab4f8" stroke-width="1.5"/>'
        '<path fill="none" stroke="#e8eaed" stroke-width="2" stroke-linecap="round" '
        'd="M16 32V16l8 10 8-10v16"/>'
        "</svg>"
    )


def _page_footer() -> str:
    return (
        '<footer class="page-footer">'
        '<span>Español (Latinoamérica)</span>'
        "<div>"
        '<a href="https://inneros.dev" rel="noopener">Ayuda</a>'
        '<a href="https://inneros.dev/privacy" rel="noopener">Privacidad</a>'
        '<a href="https://inneros.dev/terms" rel="noopener">Condiciones</a>'
        "</div>"
        "</footer>"
    )


def authorize_form_html(
    params: dict[str, str],
    issuer: str,
    *,
    active_user: str | None = None,
    error: str | None = None,
) -> str:
    hidden = "\n".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v or "")}">'
        for k, v in params.items()
    )
    error_html = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    client = html.escape(params.get("client_id", ""))
    redirect = html.escape(params.get("redirect_uri", "") or "")
    logged_in = (
        f'<div class="sso-banner">Sesión activa como <strong>{html.escape(active_user)}</strong></div>'
        if active_user
        else ""
    )
    issuer_esc = html.escape(issuer)
    brand = _brand_svg()
    footer = _page_footer()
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
        {brand}
        <span>Acceder con <strong>InnerAuth</strong></span>
      </div>
      <div class="card-body">
        <div class="col-left">
          {brand}
          <h1>Inicia sesión</h1>
          <a class="app-link" href="{redirect or issuer_esc}">Volver a la aplicación</a>
          <p class="client-line">Cliente OAuth: <strong>{client}</strong></p>
        </div>
        <div class="col-right">
          {logged_in}
          {error_html}
          <form method="post" action="{issuer_esc}/authorize">
            {hidden}
            <div class="field">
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
            InnerAuth y RalfiIA usan la misma identidad. Consulta la
            <a href="https://inneros.dev/privacy" rel="noopener">Política de privacidad</a>
            y las <a href="https://inneros.dev/terms" rel="noopener">Condiciones del servicio</a>.
          </p>
        </div>
      </div>
    </div>
  </div>
  {footer}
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
        {_brand_svg()}
        <span><strong>InnerAuth</strong> · OAuth 2.0 + PKCE</span>
      </div>
      <div class="card-body">
        <div class="col-left">
          {_brand_svg()}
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
    brand = _brand_svg()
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
        {brand}
        <span>Acceder con <strong>RalfiIA</strong></span>
      </div>
      <div class="card-body">
        <div class="col-left col-left-stack">
          <div id="panel-left-login">
            {brand}
            <h1>Inicia sesión</h1>
            <p class="client-line">Panel de control · ecosistema multi-entidad</p>
          </div>
          <div id="panel-left-register" class="hidden">
            {brand}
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