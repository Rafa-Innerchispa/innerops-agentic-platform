"""Legal and help HTML for InnerAuth."""

from raphiia_openai.oauth_legal import help_page_html, privacy_page_html, terms_page_html


def test_privacy_page_contains_brand_and_sections():
    html_text = privacy_page_html()
    assert "Política de privacidad" in html_text
    assert "/static/branding/innerauth-logo.png" in html_text
    assert "inneros_sso_session" in html_text


def test_terms_page_contains_acceptance_copy():
    html_text = terms_page_html()
    assert "Condiciones del servicio" in html_text
    assert "InnerAuth" in html_text


def test_help_page_links_metadata():
    html_text = help_page_html()
    assert "oauth-authorization-server" in html_text
    assert "Usar otra cuenta" in html_text or "Continuar" in html_text