"""Catalog and admin-page regression tests for the InnerOS portal home."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PORTAL_DIR = ROOT / "services" / "swarm_os"
if str(PORTAL_DIR) not in sys.path:
    sys.path.insert(0, str(PORTAL_DIR))

import home_catalog  # noqa: E402
import portal_server  # noqa: E402


def _admin_record():
    return {
        "username": "rlopez",
        "display_name": "Rafael López",
        "role": "admin",
        "google_email": "rlopez@innerchispa.us",
    }


def test_catalog_sections_are_bilingual_and_ids_unique():
    section_ids = [section["id"] for section in home_catalog.SECTIONS]
    assert len(section_ids) == len(set(section_ids))
    for section in home_catalog.SECTIONS:
        assert section["title"]
        assert section["title_en"]
        assert section["subtitle"]
        assert section["subtitle_en"]
        assert section["accent"].startswith("#")
        item_ids = [item["id"] for item in section["items"]]
        assert len(item_ids) == len(set(item_ids))
        for item in section["items"]:
            for key in ("title", "title_en", "desc", "desc_en", "action", "action_en", "badge", "badge_en", "icon", "url"):
                assert item[key], f"{section['id']}/{item['id']} missing {key}"


def test_admin_catalog_exposes_new_brands_and_advanced_panels():
    payload = home_catalog.catalog_for(_admin_record(), "rlopez")
    assert payload["user"]["display_name"] == "Rafael López"
    sections = {section["id"]: section for section in payload["sections"]}
    assert sections["accounting"]["title"].startswith("InnerLedger")
    assert sections["create"]["title"] == "CreatorCore"
    assert sections["work"]["title"] == "Ralfi IA y agentes"
    server_ids = {item["id"] for item in sections["servers"]["items"]}
    assert {"classic-intel", "classic-amd", "guardian", "mcp"} <= server_ids
    mcp = next(item for item in sections["servers"]["items"] if item["id"] == "mcp")
    assert mcp["url"] == "/mcp"
    assert sections["projects"]["items"]


def test_creatorcore_has_no_duplicate_or_dead_editor_targets():
    payload = home_catalog.catalog_for(_admin_record(), "rlopez")
    create = next(section for section in payload["sections"] if section["id"] == "create")
    urls = [item["url"] for item in create["items"]]
    assert len(urls) == len(set(urls))
    assert "https://studio-privado.creatorcore.ai/" in urls
    assert "https://editor-privado.creatorcore.ai/" not in urls


def test_infra_section_exposes_hosting_and_cloudflare():
    payload = home_catalog.catalog_for(_admin_record(), "rlopez")
    infra = next(section for section in payload["sections"] if section["id"] == "infra")
    urls = {item["url"] for item in infra["items"]}
    assert "https://cpanel.innerchispa.us/" in urls
    assert "https://dash.cloudflare.com/" in urls
    assert "https://my.vultr.com/" in urls


def test_ralfi_card_only_claims_verified_runtime():
    payload = home_catalog.catalog_for(_admin_record(), "rlopez")
    work = next(section for section in payload["sections"] if section["id"] == "work")
    assistant = next(item for item in work["items"] if item["id"] == "assistant")
    assert "25 MCP" in assistant["badge"]
    assert "Nexus" not in assistant["badge"]
    assert "Nexus" not in assistant["desc"]
    assert "Nexus" not in work["subtitle"]


def test_non_admin_does_not_see_admin_only_sections():
    payload = home_catalog.catalog_for({"role": "user", "google_email": "member@example.com"}, "member")
    sections = {section["id"]: section for section in payload["sections"]}
    assert "accounting" not in sections
    assert "servers" not in sections
    assert "infra" not in sections
    assert "projects" not in sections
    assert "create" in sections


def test_mcp_page_requires_admin():
    portal_server.app.dependency_overrides[portal_server.get_current_user] = lambda: "guest"
    try:
        with patch.object(portal_server, "get_user_record", return_value={"role": "user"}):
            response = TestClient(portal_server.app).get("/mcp")
        assert response.status_code == 403
    finally:
        portal_server.app.dependency_overrides.clear()


def test_mcp_page_returns_configuration_for_admin():
    portal_server.app.dependency_overrides[portal_server.get_current_user] = lambda: "rlopez"
    try:
        with patch.object(portal_server, "get_user_record", return_value=_admin_record()):
            response = TestClient(portal_server.app).get("/mcp")
        assert response.status_code == 200
        assert "Ralfi MCP" in response.text
        assert "mcp.pcdoctor.ai/router/mcp" in response.text
        assert "Cache-Control" in response.headers
    finally:
        portal_server.app.dependency_overrides.clear()


def test_home_has_animated_module_orbit_markup():
    html = (PORTAL_DIR / "portal" / "home_v2.html").read_text(encoding="utf-8")
    assert "module-orbit" in html
    assert "coreSpin" in html
    assert "CreatorCore" in html
    assert "Ralfi IA" in html
    assert "InnerLedger" in html
    assert "Access One" in html
