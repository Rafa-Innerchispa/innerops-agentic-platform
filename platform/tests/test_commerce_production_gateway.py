"""Public quote-only boundary must not expose the private commerce API."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from inneros_commerce.production_app import create_app


def test_public_reads_and_three_brand_cors(tmp_path, monkeypatch):
    monkeypatch.setenv('INNEROS_COMMERCE_DB_PATH', str(tmp_path / 'commerce.db'))
    client = TestClient(create_app())
    health = client.get('/api/commerce/health')
    assert health.status_code == 200
    assert health.json()['payments_enabled'] is False
    for host in ('innerchispa.us', 'pcdoctor.ai', 'creatorcore.ai'):
        for prefix in ('', 'www.'):
            origin = 'https://' + prefix + host
            res = client.get('/api/commerce/health', headers={'Origin': origin})
            assert res.headers.get('access-control-allow-origin') == origin
    res = client.get('/api/commerce/health', headers={'Origin': 'https://attacker.example'})
    assert 'access-control-allow-origin' not in res.headers


def test_private_routes_and_all_mutations_are_closed(tmp_path, monkeypatch):
    monkeypatch.setenv('INNEROS_COMMERCE_DB_PATH', str(tmp_path / 'commerce.db'))
    client = TestClient(create_app())
    for path in ('/api/commerce/admin/payment-deliveries/pending',
                 '/api/commerce/orders/ord_guessed?tenant_id=baires',
                 '/api/commerce/entitlements?tenant_id=baires', '/openapi.json', '/store/'):
        assert client.get(path).status_code == 403
    for path in ('/api/commerce/orders', '/api/commerce/stripe/checkout',
                 '/api/commerce/stripe/payment-link', '/api/commerce/stripe/webhook/test',
                 '/api/commerce/admin/emergency-stop?enabled=true'):
        assert client.post(path, json={}).status_code == 403
    assert client.get('/api/commerce/health').json()['payments_enabled'] is False


def test_catalog_drafts_and_parameter_smuggling_closed(tmp_path, monkeypatch):
    monkeypatch.setenv('INNEROS_COMMERCE_DB_PATH', str(tmp_path / 'commerce.db'))
    monkeypatch.delenv('INNEROS_COMMERCE_LAB_DEMO', raising=False)
    client = TestClient(create_app())
    for seller in ('ent_innerchispa', 'ent_pcdoctor'):
        url = '/api/commerce/catalog/' + seller
        for query in ('?public_only=false', '?storefront=true',
                      '?public_only=true&public_only=false', '?storefront=1', '?unexpected=1'):
            assert client.get(url + query).status_code == 403
        data = client.get(url + '?public_only=true').json()
        assert data['mode'] == 'public'
        assert not any(i['sku'] == 'SKU-BUILDINGS-ACCESS-ONE' for i in data['items'])


def test_restart_keeps_private_state_and_disabled_payments(tmp_path, monkeypatch):
    db = tmp_path / 'commerce.db'
    monkeypatch.setenv('INNEROS_COMMERCE_DB_PATH', str(db))
    first = TestClient(create_app())
    assert first.get('/api/commerce/health').json()['catalog_skus'] == 238
    second = TestClient(create_app())
    assert db.is_file()
    assert second.get('/api/commerce/plane').json()['mode'] == 'quote_only'
    assert second.get('/api/commerce/health').json()['payments_enabled'] is False
