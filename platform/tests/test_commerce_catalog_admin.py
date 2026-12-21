"""Persistent owner offers, session/CSRF and preservation of existing customers."""
from dataclasses import replace
from decimal import Decimal
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inneros_commerce.api import router, set_service
from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.catalog_admin import OfferEdit, save_offer
from inneros_commerce.credentials import MapCredentialBroker
from inneros_commerce.models import CartLine, SellerEntity
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('INNEROS_COMMERCE_ADMIN_TOKEN', 'admin-test-'+'x'*40)
    monkeypatch.setenv('INNEROS_COMMERCE_ADMIN_ORIGIN', 'https://commerce.test')
    monkeypatch.setenv('INNEROS_COMMERCE_ORDER_SECRET', 'order-test-'+'y'*40)
    svc=CommerceService(store=CommerceStore(tmp_path/'catalog.db'), catalog=CatalogService(LAB_DEMO_CATALOG),broker=MapCredentialBroker({}),use_owner_vault=False)
    set_service(svc)
    app=FastAPI();app.include_router(router)
    return TestClient(app,base_url='https://commerce.test'),svc,tmp_path/'catalog.db'


def login(client):
    r=client.post('/api/commerce/admin/session',headers={'Origin':'https://commerce.test','X-InnerOS-Commerce-Admin':'admin-test-'+'x'*40})
    assert r.status_code==200
    cookie=r.headers['set-cookie'];assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=strict' in cookie
    return {'Origin':'https://commerce.test','X-Commerce-CSRF':r.json()['csrf']}


def payload(**kw):
    return dict(revision=0,title='Nueva oferta aprobada',unit_price='25.00',billing_kind='one_time',publish=True,quote=True,order=True,stripe_test=False,stripe_live=False,channels=['innerchispa','pcdoctor','creatorcore'],includes=['Alcance específico aprobado'],reason='Precio de nuevas ventas aprobado',**kw)


def test_login_csrf_and_scope(setup):
    client,svc,_=setup
    assert client.get('/api/commerce/admin/catalog').status_code==401
    assert client.post('/api/commerce/admin/session',headers={'Origin':'https://evil.test'}).status_code==403
    headers=login(client)
    assert client.get('/api/commerce/admin/catalog').json()['scope']=='storefront_only'
    assert client.post('/api/commerce/admin/catalog/SKU-CONNECT-BIZ',json=payload()).status_code==403
    before=svc.pricing.quote(seller_entity=SellerEntity.INNERCHISPA_LLC,tenant_id='baires',lines=[CartLine('SKU-CONNECT-BIZ',1)],intent='order')
    r=client.post('/api/commerce/admin/catalog/SKU-CONNECT-BIZ',json=payload(),headers=headers)
    assert r.status_code==200 and r.json()['item']['revision']==1
    new=svc.pricing.quote(seller_entity=SellerEntity.INNERCHISPA_LLC,tenant_id='storefront',lines=[CartLine('SKU-CONNECT-BIZ',1)],intent='order')
    old=svc.pricing.quote(seller_entity=SellerEntity.INNERCHISPA_LLC,tenant_id='baires',lines=[CartLine('SKU-CONNECT-BIZ',1)],intent='order')
    assert new.total==Decimal('25.00') and old.total==before.total==Decimal('49.00')
    assert svc.catalog.get('SKU-CONNECT-BIZ').unit_price==Decimal('49.00')
    assert client.post('/api/commerce/admin/catalog/SKU-CONNECT-BIZ',json=payload(),headers=headers).status_code==409
    assert client.get('/api/commerce/admin/catalog/SKU-CONNECT-BIZ/history').json()['items'][0]['revision']==1
    # Session cookie grants catalog access, never existing admin activation/payment operations.
    assert client.post('/api/commerce/admin/orders/nonexistent/activate',headers=headers).status_code in (401,403)
    assert client.post('/api/commerce/admin/session/logout',json={},headers=headers).status_code==200
    assert client.get('/api/commerce/admin/catalog').status_code==401


def test_persistence_and_old_order_snapshot(setup):
    client,svc,path=setup
    created=svc.create_order(seller_entity=SellerEntity.INNERCHISPA_LLC,tenant_id='storefront',lines=[{'sku':'SKU-CONNECT-BIZ','quantity':1}],buyer_email='test@example.com',terms_version='test',client_ip='127.0.0.1',order_intent='order',notify_buyer=False)
    assert created['ok']
    order_id=created['order']['order_id'];total=svc.store.get_order(order_id)['total']
    save_offer(svc.store,svc.catalog.get('SKU-CONNECT-BIZ'),OfferEdit(**payload()))
    assert svc.store.get_order(order_id)['total']==total
    reopened=CommerceService(store=CommerceStore(path),catalog=CatalogService(LAB_DEMO_CATALOG),broker=MapCredentialBroker({}),use_owner_vault=False)
    assert reopened.catalog.get_for_tenant('SKU-CONNECT-BIZ','storefront').unit_price==Decimal('25.00')
    assert reopened.catalog.get_for_tenant('SKU-CONNECT-BIZ','baires').unit_price==Decimal('49.00')


@pytest.mark.parametrize('updates',[
    {'publish':False}, {'unit_price':None}, {'includes':[]}, {'channels':[]},
    {'channels':['innerchispa','innerchispa']}, {'billing_kind':'monthly','stripe_test':True},
    {'stripe_live':True}, {'tenant_id':'baires'}, {'unit_price':'-1.00'}, {'unit_price':'1.001'}
])
def test_invalid_or_unsafe_activation_rejected(setup,updates):
    client,svc,_=setup;headers=login(client);body=payload();body.update(updates)
    assert client.post('/api/commerce/admin/catalog/SKU-CONNECT-BIZ',json=body,headers=headers).status_code==422
    assert svc.store._conn.execute('SELECT COUNT(*) FROM storefront_offers').fetchone()[0]==0


def test_readonly_blocks_catalog_mutation(setup,monkeypatch):
    client,_,_=setup;headers=login(client)
    monkeypatch.setenv('INNEROS_COMMERCE_ROLE','backup_readonly')
    assert client.post('/api/commerce/admin/catalog/SKU-CONNECT-BIZ',json=payload(),headers=headers).status_code==503


def test_managed_catalog_starts_closed_and_filters_channels(setup,monkeypatch):
    client,svc,_=setup
    monkeypatch.setenv('INNEROS_COMMERCE_MANAGED_STOREFRONT','true')
    assert client.get('/api/commerce/catalog/ent_innerchispa?storefront=true').json()['items']==[]
    assert svc.catalog.get_for_tenant('SKU-CONNECT-BIZ','storefront') is None
    assert svc.catalog.get_for_tenant('SKU-CONNECT-BIZ','baires') is not None
    body=payload();body['channels']=['pcdoctor']
    headers=login(client)
    assert client.post('/api/commerce/admin/catalog/SKU-CONNECT-BIZ',json=body,headers=headers).status_code==200
    assert len(client.get('/api/commerce/catalog/ent_innerchispa?storefront=true&channel=pcdoctor').json()['items'])==1
    assert client.get('/api/commerce/catalog/ent_innerchispa?storefront=true&channel=innerchispa').json()['items']==[]
    assert client.get('/api/commerce/catalog/ent_innerchispa?storefront=true&channel=invalid').status_code==422
    assert client.post('/api/commerce/admin/catalog-payments',json={'enabled':True,'reason':'Prueba sin credenciales'},headers=headers).status_code==422


def test_owner_inbox_preserves_needs_and_queues_email_only(setup,monkeypatch):
    client,svc,_=setup
    monkeypatch.setenv('INNEROS_COMMERCE_OWNER_EMAIL','owner@example.com')
    headers=login(client)
    r=svc.create_commercial_quote(seller_entity=SellerEntity.INNERCHISPA_LLC,tenant_id='storefront',lines=[{'sku':'SKU-CONNECT-BIZ','quantity':1}],buyer_email='buyer@example.com',notes='Ubicación: Guayaquil; necesidad de prueba')
    assert r['ok']
    received=client.get('/api/commerce/admin/requests').json()
    assert received['quotes'][0]['notes']=='Ubicación: Guayaquil; necesidad de prueba'
    pending=svc.store.list_pending_emails()
    assert any(x['template']=='owner_quote_received' and x['recipient']=='owner@example.com' for x in pending)
    assert received['email_delivery']=='pending_or_unverified'
