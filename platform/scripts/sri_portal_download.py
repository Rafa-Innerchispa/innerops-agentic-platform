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
from datetime import datetime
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


def _launch_context(p: Any, profile_dir: Path, *, headless: bool) -> Any:
    _disable_password_manager(profile_dir)
    kwargs = {
        "headless": headless,
        "viewport": {"width": 1440, "height": 960},
        "ignore_https_errors": True,
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
        ),
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--disable-save-password-bubble",
            "--disable-features=PasswordManagerOnboarding,PasswordGeneration,AutofillServerCommunication",
        ],
    }
    if os.name == "nt" and not headless:
        try:
            edge_kwargs = dict(kwargs)
            edge_kwargs["user_agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
            )
            return p.chromium.launch_persistent_context(str(profile_dir), channel="msedge", **edge_kwargs)
        except Exception:
            pass
    return p.chromium.launch_persistent_context(str(profile_dir), **kwargs)


def _disable_password_manager(profile_dir: Path) -> None:
    """Suppress Edge/Chromium's save-password bubble for unattended runs."""
    prefs_path = profile_dir / "Default" / "Preferences"
    try:
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {}
        if prefs_path.is_file():
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        data["credentials_enable_service"] = False
        profile = data.get("profile") if isinstance(data.get("profile"), dict) else {}
        profile["password_manager_enabled"] = False
        profile["password_manager_leak_detection"] = False
        data["profile"] = profile
        prefs_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _query_received_invoices(page: Any, *, year: int, month: int, day: int, document_type: int) -> dict[str, Any]:
    try:
        page.wait_for_selector("#frmPrincipal\\:ano", timeout=20000)
        page.select_option("#frmPrincipal\\:ano", value=str(year))
        page.select_option("#frmPrincipal\\:mes", value=str(month))
        page.select_option("#frmPrincipal\\:dia", value=str(day))
        page.select_option("#frmPrincipal\\:cmbTipoComprobante", value=str(document_type))
        # Give reCAPTCHA Enterprise time to finish rendering and observe the
        # form state before requesting the token.
        page.wait_for_timeout(5000)
        # The SRI button's inline onclick fires PrimeFaces before reCAPTCHA's
        # async token callback.  Execute the real enterprise flow and wait for
        # its onSubmit() -> rcBuscar() callback.
        page.evaluate("executeRecaptcha('consulta_cel_recibidos','SI')")
        for _ in range(30):
            page.wait_for_timeout(1000)
            if page.locator('[id="frmPrincipal:tablaCompRecibidos"]').count() > 0:
                return {"ok": True}
            body = page.locator("body").inner_text()
            if "Captcha incorrecta" in body:
                return {"ok": False, "error": "sri_portal_captcha_failed"}
        return {"ok": False, "error": "sri_portal_query_timeout", "url": page.url}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "sri_portal_query_failed", "detail": type(exc).__name__}


def _download_received_table(
    page: Any,
    output_dir: Path,
    *,
    year: int,
    month: int,
    download: bool,
    kinds: tuple[str, ...],
    max_pages: int,
) -> dict[str, Any]:
    month_dir = output_dir / f"{year:04d}-{month:02d}"
    month_dir.mkdir(parents=True, exist_ok=True)
    downloaded: list[dict[str, Any]] = []
    rows_seen = 0
    pages_seen = 0
    for page_index in range(max(1, max_pages)):
        table = page.locator('[id="frmPrincipal:tablaCompRecibidos"]')
        if table.count() == 0:
            break
        pages_seen += 1
        rows_seen += max(0, table.locator("tr").count() - 1)
        anchors = table.locator("a")
        links: list[tuple[str, str, str]] = []
        for i in range(anchors.count()):
            anchor = anchors.nth(i)
            anchor_id = str(anchor.get_attribute("id") or "")
            if "lnkXml" in anchor_id and "xml" in kinds:
                kind = "xml"
            elif "lnkPdf" in anchor_id and "pdf" in kinds:
                kind = "pdf"
            else:
                continue
            row_match = re.search(r":tablaCompRecibidos:(\d+):", anchor_id)
            clave = ""
            if row_match:
                row_index = int(row_match.group(1))
                try:
                    # Table rows: 0=header, 1=paginator, 2=first data row.
                    row_text = table.locator("tr").nth(row_index + 2).inner_text()
                    found = re.search(r"\b\d{49}\b", row_text)
                    clave = found.group(0) if found else ""
                except Exception:
                    clave = ""
            links.append((anchor_id, kind, clave))
        if download:
            for anchor_id, kind, clave in links:
                try:
                    if clave:
                        pre_target = month_dir / f"{clave}.{kind}"
                        if pre_target.exists() and pre_target.stat().st_size > 0:
                            downloaded.append({"file": str(pre_target), "bytes": pre_target.stat().st_size, "kind": kind, "clave": clave, "skipped": "exists"})
                            continue
                    locator = page.locator(f'[id="{anchor_id}"]')
                    with page.expect_download(timeout=60000) as download_info:
                        locator.click(no_wait_after=True)
                    download_obj = download_info.value
                    base = clave or re.sub(r"[^A-Za-z0-9._-]+", "_", download_obj.suggested_filename or f"comprobante.{kind}")[:180]
                    if not base.lower().endswith(f".{kind}"):
                        base = f"{base}.{kind}"
                    suggested = base
                    target = month_dir / suggested
                    if target.exists() and target.stat().st_size > 0:
                        downloaded.append({"file": str(target), "bytes": target.stat().st_size, "kind": kind, "clave": clave, "skipped": "exists"})
                        continue
                    download_obj.save_as(str(target))
                    downloaded.append({"file": str(target), "bytes": target.stat().st_size, "kind": kind, "clave": clave})
                except Exception as exc:  # noqa: BLE001
                    downloaded.append({"kind": kind, "anchor_id": anchor_id, "clave": clave, "error": type(exc).__name__})
        next_btn = page.locator(".ui-paginator-next").first
        try:
            classes = str(next_btn.get_attribute("class") or "") if next_btn.count() else ""
            if not next_btn.count() or "ui-state-disabled" in classes:
                break
            next_btn.click()
            page.wait_for_timeout(6000)
        except Exception:
            break
    return {
        "rows_seen": rows_seen,
        "pages_seen": pages_seen,
        "download_links_seen": len(downloaded),
        "downloaded": downloaded,
        "month_dir": str(month_dir),
    }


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
    year: int | None = None,
    month: int | None = None,
    day: int = 0,
    document_type: int = 1,
    kinds: tuple[str, ...] = ("xml",),
    max_pages: int = 5,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return {"ok": False, "error": "playwright_not_installed"}
    user_value, password_value = _credentials(user, password)
    output_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    query_year = int(year or now.year)
    query_month = int(month or (now.month - 1 if now.month > 1 else 12))
    with sync_playwright() as p:
        context = _launch_context(p, profile_dir, headless=headless and not interactive)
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
            query = _query_received_invoices(
                page,
                year=query_year,
                month=query_month,
                day=day,
                document_type=document_type,
            )
            if not query.get("ok"):
                return {**query, "url": page.url, "title": page.title(), "profile_dir": str(profile_dir)}
            table_result = _download_received_table(
                page,
                output_dir,
                year=query_year,
                month=query_month,
                download=download,
                kinds=kinds,
                max_pages=max_pages,
            )
            inventory = {
                "ok": True,
                "url": page.url,
                "title": page.title(),
                "year": query_year,
                "month": query_month,
                "day": day,
                "document_type": document_type,
                "profile_dir": str(profile_dir),
                "output_dir": str(output_dir),
                **table_result,
            }
            (output_dir / "sri_portal_result.json").write_text(
                json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return inventory
        finally:
            context.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Descarga comprobantes recibidos del portal SRI con Playwright.")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd() / "sri_comprobantes")
    parser.add_argument("--profile-dir", type=Path, default=default_profile_dir())
    parser.add_argument("--user")
    parser.add_argument("--password")
    parser.add_argument("--interactive", action="store_true", help="Abre el navegador visible para iniciar sesión manualmente una vez.")
    parser.add_argument("--headless", action="store_true", help="Usa modo headless (el captcha del SRI puede rechazarlo).")
    parser.add_argument("--download", action="store_true", help="Descarga los comprobantes de la tabla.")
    parser.add_argument("--year", type=int)
    parser.add_argument("--month", type=int)
    parser.add_argument("--day", type=int, default=0)
    parser.add_argument("--document-type", type=int, default=1, help="1 Factura, 6 Retención, etc.")
    parser.add_argument("--kind", choices=["xml", "pdf", "both"], default="xml")
    parser.add_argument("--max-pages", type=int, default=5)
    parser.add_argument("--max-links", type=int, default=500)
    args = parser.parse_args()
    result = run(
        output_dir=args.output_dir,
        profile_dir=args.profile_dir,
        user=args.user,
        password=args.password,
        interactive=args.interactive,
        headless=args.headless,
        download=args.download,
        max_links=max(1, min(args.max_links, 5000)),
        year=args.year,
        month=args.month,
        day=args.day,
        document_type=args.document_type,
        kinds=("xml", "pdf") if args.kind == "both" else (args.kind,),
        max_pages=max(1, min(args.max_pages, 50)),
    )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
