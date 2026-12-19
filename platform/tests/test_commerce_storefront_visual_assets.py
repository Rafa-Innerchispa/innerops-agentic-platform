from pathlib import Path
import hashlib
import re

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "deploy" / "commerce-storefront"
FAMILIES = ["connect", "cloud", "creator", "web", "localai", "academy", "equipment", "hosting"]


def test_animated_family_illustrations_are_referenced_and_present():
    js = (STORE / "assets" / "commerce.js").read_text(encoding="utf-8")
    assert "family-minis" not in js
    for kind in FAMILIES:
        assert f"family-{kind}.svg?v=20261217-motion" in js
        svg = STORE / "assets" / "media" / f"family-{kind}.svg"
        assert svg.is_file(), svg
        body = svg.read_text(encoding="utf-8")
        assert "ic-scene-float" in body
        assert "ic-scene-float-alt" in body
        assert "ic-scene-flow" in body
        assert "@keyframes ic-family-float" in body
        assert "prefers-reduced-motion" in body


def test_every_storefront_page_uses_current_commerce_js_version():
    js = STORE / "assets" / "commerce.js"
    version = hashlib.sha256(js.read_bytes()).hexdigest()[:12]
    pattern = re.compile(r"commerce\.js\?v=([A-Za-z0-9_-]+)")
    pages = sorted(STORE.rglob("*.html"))
    referenced = []
    for page in pages:
        matches = pattern.findall(page.read_text(encoding="utf-8"))
        if matches:
            referenced.append(page)
            assert matches == [version], (page, matches, version)
    assert len(referenced) == 18


def test_every_storefront_page_uses_current_products_js_version():
    products = STORE / "assets" / "products.js"
    version = hashlib.sha256(products.read_bytes()).hexdigest()[:12]
    pattern = re.compile(r"products\.js\?v=([A-Za-z0-9_-]+)")
    pages = sorted(STORE.rglob("*.html"))
    referenced = []
    for page in pages:
        matches = pattern.findall(page.read_text(encoding="utf-8"))
        if matches:
            referenced.append(page)
            assert matches == [version], (page, matches, version)
    assert len(referenced) == 18


def test_pcdoctor_summary_routes_to_real_pcdoctor_site():
    products = (STORE / "assets" / "products.js").read_text(encoding="utf-8")
    commerce = (STORE / "assets" / "commerce.js").read_text(encoding="utf-8")
    assert 'primaryHref: t("https://pcdoctor.ai/", "https://pcdoctor.ai/en/")' in products
    assert 'primaryLabel: t("Entrar a PC Doctor", "Enter PC Doctor")' in products
    assert 'secondaryHref: "#next-step"' in products
    assert 'secondaryLabel: t("Solicitar diagnóstico", "Request an assessment")' in products
    for phrase in (
        "Servidores e IA privada",
        "Seguridad y operación conectada",
        "Redes, instalación y soporte",
        "La contratación se coordina directamente con PC Doctor.",
    ):
        assert phrase in products
    assert 't("PC Doctor · Servicios técnicos", "PC Doctor · Technical services")' in commerce
    assert 'd.primaryHref || "#next-step"' in commerce


def test_brand_vitrinas_keep_family_scope():
    commerce = (STORE / "assets" / "commerce.js").read_text(encoding="utf-8")
    assert 'pcdoctor: new Set(["brain", "creator", "web", "equipment", "localai"])' in commerce
    assert 'creatorcore: new Set(["creator", "web"])' in commerce
    assert "if (channel !== \"innerchispa\") return showcase();" in commerce
    assert "families.filter(familyAllowed)" in commerce
    assert "x[0] !== id && familyAllowed(x)" in commerce
