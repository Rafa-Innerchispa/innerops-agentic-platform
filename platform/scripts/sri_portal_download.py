#!/usr/bin/env python3
"""Playwright downloader for SRI en Línea "Comprobantes electrónicos recibidos".

The script works with a persistent Chromium profile so a successful login can
be reused without storing the SRI password.  Credentials may be supplied via
environment variables (``SRI_PORTAL_USER`` / ``SRI_PORTAL_PASSWORD``) or the
owner vault category ``sri_portal`` (keys ``usuario`` and ``password``).

It is intentionally diagnostic-first: by default it opens the received-invoices
page, writes a JSON inventory of visible links and only downloads links that
look like XML/PDF when ``--download`` is passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

RECEIVED_URL = os.getenv(
    "SRI_PORTAL_RECEIVED_URL",
    "https://srienlinea.sri.gob.ec/tuportal-internet/accederAplicacion.jspa?redireccion=57&idGrupo=55",
)
LOGIN_MARKER = "/auth/realms/"


def default_profile_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
        return base / "InnerOS" / "sri_portal_profile"
    return Path.home() / ".local/state/inneros/sri_portal_profile"


def _vault_credentials() -> tuple[str, str]:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from raphiia_openai import owner_vault  # type: ignore

        out: dict[str, str] = {}
        for key in ("usuario", "password"):
            result = owner_vault.get_owner_credential(key, category="sri_portal", reveal=True, actor="RAFAEL")
            if result.get("ok"):
                out[key] = str(result.get("secret") or "")
        return out.get("usuario", ""), out.get("password", "")
    except Exception:
        return "", ""


def _credentials(cli_user: str | None, cli_password: str | None) -> tuple[str, str]:
    if cli_user and cli_password:
        return cli_user.strip(), cli_password
    env_user = os.getenv("SRI_PORTAL_USER", "").strip()
    env_password = os.getenv("SRI_PORTAL_PASSWORD", "")
    if env_user and env_password:
        return env_user, env_password
    return _vault_credentials()


def _is_login_page(page: Any) -> bool:
    try:
        return LOGIN_MARKER in page.url or page.locator("#usuario").count() > 0
    except Exception:
        return False


def _login(page: Any, user: str, password: str, *, interactive: bool) -> dict[str, Any]:
    if not _is_login_page(page):
        return {"ok": True, "already_authenticated": True}
    if user and password:
        page.fill("#usuario", user)
        ci_extra = os.getenv("SRI_PORTAL_CI_ADICIONAL", "").strip()
        if ci_extra and page.locator("#ciAdicional").count():
            page.fill("#ciAdicional", ci_extra)
        page.fill("#password", password)
        page.click("#kc-login")
        page.wait_for_timeout(10000)
        if _is_login_page(page):
            return {"ok": False, "error": "sri_portal_login_failed"}
        return {"ok": True, "authenticated": True}
    if interactive:
        print("Inicia sesión manualmente en la ventana de Chromium y pulsa Enter aquí…", file=sys.stderr)
        try:
            input()
        except EOFError:
            return {"ok": False, "error": "sri_portal_interactive_aborted"}
        page.wait_for_timeout(5000)
        if _is_login_page(page):
            return {"ok": False, "error": "sri_portal_login_not_completed"}
        return {"ok": True, "authenticated": True, "interactive": True}
    return {"ok": False, "error": "sri_portal_credentials_required"}


def _visible_links(page: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for frame in page.frames:
        try:
            anchors = frame.locator("a")
            count = anchors.count()
        except Exception:
            continue
        for index in range(min(count, 5000)):
            try:
                anchor = anchors.nth(index)
                href = str(anchor.get_attribute("href") or "").strip()
                text = " ".join(anchor.inner_text().split())[:300]
                onclick = str(anchor.get_attribute("onclick") or "").strip()[:500]
                if not href and not onclick:
                    continue
                absolute = urljoin(frame.url or page.url, href) if href and not href.startswith(("javascript:", "#")) else href
                key = (absolute, text)
                if key in seen:
                    continue
                seen.add(key)
                rows.append({"href": absolute, "text": text, "onclick": onclick, "frame_url": frame.url})
            except Exception:
                continue
    return rows


def _is_download_link(link: dict[str, Any]) -> bool:
    blob = f"{link.get('href', '')} {link.get('text', '')} {link.get('onclick', '')}".lower()
    if any(token in blob for token in (".xml", ".pdf", "descargar", "download", "ride", "comprobante")):
        return True
    return False


def _filename_for(link: dict[str, Any], index: int) -> str:
    href = str(link.get("href") or "")
    clean = href.split("?", 1)[0].rstrip("/")
    name = clean.rsplit("/", 1)[-1] if "/" in clean else ""
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:160]
    if not name or "." not in name:
        ext = ".xml" if "xml" in (href + " " + str(link.get("text") or "")).lower() else ".pdf"
        name = f"comprobante_{index:04d}{ext}"
    return name


def run(
    *,
    output_dir: Path,
    profile_dir: Path,
    user: str | None = None,
    password: str | None = None,
    interactive: bool = False,
    headless: bool = True,
    download: bool = False,
    max_links: int = 500,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return {"ok": False, "error": "playwright_not_installed"}
    user_value, password_value = _credentials(user, password)
    output_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(profile_dir),
            headless=headless and not interactive,
            viewport={"width": 1440, "height": 960},
            ignore_https_errors=True,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
            ),
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(RECEIVED_URL, wait_until="commit", timeout=45000)
            page.wait_for_timeout(5000)
            auth = _login(page, user_value, password_value, interactive=interactive)
            if not auth.get("ok"):
                return {
                    **auth,
                    "url": page.url,
                    "title": page.title(),
                    "profile_dir": str(profile_dir),
                    "hint": "Provee SRI_PORTAL_USER/SRI_PORTAL_PASSWORD, guarda usuario/password en owner_vault categoría sri_portal, o usa --interactive.",
                }
            # If login landed on the portal home instead of received invoices, navigate again.
            if "recibidos" not in page.url.lower() and "accederAplicacion" not in page.url.lower():
                page.goto(RECEIVED_URL, wait_until="commit", timeout=45000)
                page.wait_for_timeout(5000)
            links = _visible_links(page)
            inventory = {
                "ok": True,
                "url": page.url,
                "title": page.title(),
                "links_total": len(links),
                "download_candidates": [row for row in links if _is_download_link(row)][:max_links],
                "links": links[:max_links],
                "downloaded": [],
                "profile_dir": str(profile_dir),
                "output_dir": str(output_dir),
            }
            (output_dir / "sri_portal_links.json").write_text(
                json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if download:
                for idx, link in enumerate(inventory["download_candidates"]):
                    href = str(link.get("href") or "")
                    if not href or href.startswith("javascript:"):
                        continue
                    try:
                        response = context.request.get(href, timeout=60000)
                        if not response.ok:
                            continue
                        filename = _filename_for(link, idx)
                        target = output_dir / filename
                        target.write_bytes(response.body())
                        inventory["downloaded"].append(
                            {"file": str(target), "bytes": target.stat().st_size, "href": href, "text": link.get("text")}
                        )
                    except Exception as exc:  # noqa: BLE001
                        inventory["downloaded"].append({"href": href, "error": type(exc).__name__})
            return inventory
        finally:
            context.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Descarga comprobantes recibidos del portal SRI con Playwright.")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd() / "sri_comprobantes")
    parser.add_argument("--profile-dir", type=Path, default=default_profile_dir())
    parser.add_argument("--user")
    parser.add_argument("--password")
    parser.add_argument("--interactive", action="store_true", help="Abre Chromium visible para iniciar sesión manualmente una vez.")
    parser.add_argument("--headed", action="store_true", help="Muestra Chromium aunque no sea interactivo.")
    parser.add_argument("--download", action="store_true", help="Descarga enlaces XML/PDF detectados.")
    parser.add_argument("--max-links", type=int, default=500)
    args = parser.parse_args()
    result = run(
        output_dir=args.output_dir,
        profile_dir=args.profile_dir,
        user=args.user,
        password=args.password,
        interactive=args.interactive,
        headless=not args.headed,
        download=args.download,
        max_links=max(1, min(args.max_links, 5000)),
    )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
