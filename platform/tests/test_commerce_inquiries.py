"""Requests survive retries and restarts without prices, orders or Baires writes."""
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inneros_commerce.api import router, set_service
from inneros_commerce.catalog import CatalogService, LAB_DEMO_CATALOG
from inneros_commerce.credentials import MapCredentialBroker
from inneros_commerce.service import CommerceService
from inneros_commerce.store import CommerceStore


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('INNEROS_COMMERCE_ADMIN_TOKEN', 'inquiry-test-'+'x'*40)
    monkeypatch.setenv('INNEROS_COMMERCE_ADMIN_ORIGIN', 'https://www.innerchispa.us')
    monkeypatch.setenv('INNEROS_COMMERCE_WRITE_ENABLED', 'true')
    monkeypatch.setenv('INNEROS_COMMERCE_ROLE', 'primary')
    path = tmp_path/'commerce.db'
    svc = CommerceService(store=CommerceStore(path), catalog=CatalogService(LAB_DEMO_CATALOG), broker=MapCredentialBroker({}), use_owner_vault=False)
    set_service(svc)
    app = FastAPI(); app.include_router(router)
    return TestClient(app, base_url='https://www.innerchispa.us'), svc, path


def payload(**overrides):
    return dict(request_id=str(uuid4()), product='brain', channel='innerchispa', language='es', name='QA Inquiry', email='qa@example.com', company='', location='', needs='Necesitamos organizar los documentos del equipo.', consent=True, **overrides)


@pytest.mark.parametrize('channel,origin', [('innerchispa','https://www.innerchispa.us'),('pcdoctor','https://pcdoctor.ai'),('creatorcore','https://creatorcore.ai')])
def test_saved_from_three_brands_without_offer_or_order(setup,channel,origin):
    client,svc,path=setup; body=payload();body['channel']=channel
    before=svc.store.payments_enabled()
    response=client.post('/api/commerce/inquiries',json=body,headers={'Origin':origin})
    assert response.status_code==201
    receipt=response.json();assert receipt['reference'].startswith('ICQ-')
    assert set(receipt)=={'ok','reference','status','duplicate'}
    again=client.post('/api/commerce/inquiries',json=body,headers={'Origin':origin})
    assert again.json()['reference']==receipt['reference'] and again.json()['duplicate']
    store=CommerceStore(path)
    row=store._conn.execute('SELECT * FROM storefront_inquiries').fetchone()
    assert row['needs']==body['needs'] and row['channel']==channel
    assert store._conn.execute('SELECT COUNT(*) FROM storefront_inquiries').fetchone()[0]==1
    for table in ('commercial_orders','commercial_quotes','commercial_payments','fulfillments'):
        assert store._conn.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]==0
    assert svc.store.payments_enabled()==before
    body['needs']='Una solicitud diferente con la misma clave.'
    assert client.post('/api/commerce/inquiries',json=body,headers={'Origin':origin}).status_code==409


@pytest.mark.parametrize('change',[{'product':'not-real'},{'channel':'baires'},{'email':'bad'},{'consent':False},{'needs':'short'},{'website':'spam.example'},{'tenant_id':'baires'}])
def test_invalid_submissions_do_not_store(setup,change):
    client,svc,_=setup;body=payload();body.update(change)
    assert client.post('/api/commerce/inquiries',json=body,headers={'Origin':'https://www.innerchispa.us'}).status_code==422
    assert svc.store._conn.execute('SELECT COUNT(*) FROM storefront_inquiries').fetchone()[0]==0


def test_origin_readonly_and_protected_owner_inbox(setup,monkeypatch):
    client,svc,_=setup;body=payload()
    assert client.post('/api/commerce/inquiries',json=body).status_code==403
    assert client.post('/api/commerce/inquiries',json=body,headers={'Origin':'https://other.example'}).status_code==403
    monkeypatch.setenv('INNEROS_COMMERCE_WRITE_ENABLED','false')
    assert client.post('/api/commerce/inquiries',json=body,headers={'Origin':'https://www.innerchispa.us'}).status_code==503
    monkeypatch.setenv('INNEROS_COMMERCE_WRITE_ENABLED','true')
    assert client.post('/api/commerce/inquiries',json=body,headers={'Origin':'https://www.innerchispa.us'}).status_code==201
    assert client.get('/api/commerce/admin/requests').status_code==401
    assert client.get('/api/commerce/inquiries').status_code==405
    login=client.post('/api/commerce/admin/session',headers={'Origin':'https://www.innerchispa.us','X-InnerOS-Commerce-Admin':'inquiry-test-'+'x'*40})
    assert login.status_code==200
    rows=client.get('/api/commerce/admin/requests').json()['inquiries']
    assert len(rows)==1 and rows[0]['email']==body['email'] and rows[0]['product_name']=='Second Brain'
