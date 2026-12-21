"""Owner-only delivery, durable claims and honest SMTP result handling."""
import os
import sys
import time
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
from inneros_commerce import inquiry_notices as notices


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('INNEROS_COMMERCE_NOTICE_ENABLED', 'true')
    monkeypatch.setenv('INNEROS_COMMERCE_OWNER_EMAIL', 'info@innerchispa.us')
    monkeypatch.setenv('INNEROS_COMMERCE_ROLE', 'primary')
    monkeypatch.setenv('INNEROS_COMMERCE_WRITE_ENABLED', 'true')
    store = CommerceStore(tmp_path/'commerce.db')
    svc = CommerceService(store=store, catalog=CatalogService(LAB_DEMO_CATALOG), broker=MapCredentialBroker({}), use_owner_vault=False)
    set_service(svc); app=FastAPI();app.include_router(router)
    return TestClient(app,base_url='https://www.innerchispa.us'),store


def post(client, **updates):
    body=dict(request_id=str(uuid4()),product='brain',channel='innerchispa',name='QA Notice',
              email='buyer@example.com',needs='Organizar los documentos de nuestro equipo.',consent=True)
    body.update(updates)
    response=client.post('/api/commerce/inquiries',json=body,headers={'Origin':'https://www.innerchispa.us'})
    assert response.status_code==201
    return body,response.json()


class Sender:
    def __init__(self, status='sent'): self.calls=[];self.status=status
    def configured(self): return True
    def send(self,row):
        message=notices._message(row)
        self.calls.append(message)
        return dict(status=self.status, message_id=str(message['Message-ID']), error=None if self.status=='sent' else 'test_failure')


@pytest.mark.parametrize('brand',['innerchispa','pcdoctor','creatorcore'])
def test_committed_once_owner_only_and_reply_to(setup,brand):
    client,store=setup;body,receipt=post(client,channel=brand)
    assert client.post('/api/commerce/inquiries',json=body,headers={'Origin':'https://www.innerchispa.us'}).json()['duplicate']
    sender=Sender();notices.process_batch(store,sender=sender)
    reopened=CommerceStore(store._path);notices.process_batch(reopened,sender=sender)
    assert len(sender.calls)==1
    msg=sender.calls[0]
    assert str(msg['To'])=='info@innerchispa.us' and str(msg['Reply-To'])=='buyer@example.com'
    assert receipt['reference'] in str(msg['Subject']) and str(msg['X-Commerce-Brand'])==brand
    assert store._conn.execute('SELECT status,attempts FROM storefront_inquiry_notices').fetchone()[:]==('sent',1)
    assert notices.worker_state(store)['running']


@pytest.mark.parametrize('state',['pending','failed','blocked','uncertain'])
def test_failure_states_are_not_sent_and_retries_are_delayed(setup,state):
    client,store=setup;post(client);sender=Sender(state)
    notices.process_batch(store,sender=sender)
    notices.process_batch(store,sender=sender)
    row=store._conn.execute('SELECT * FROM storefront_inquiry_notices').fetchone()
    assert row['status']==state and row['sent_at'] is None
    assert len(sender.calls)==1


def test_claim_is_exclusive_and_expired_claim_is_not_blindly_resent(setup):
    client,store=setup;post(client)
    one=notices._claim(store);assert one
    second=CommerceStore(store._path)
    assert notices._claim(second) is None
    store._conn.execute('UPDATE storefront_inquiry_notices SET lease_until=?',(time.time()-1,));store._conn.commit()
    assert notices._claim(second) is None
    assert second._conn.execute('SELECT status FROM storefront_inquiry_notices').fetchone()[0]=='uncertain'


def test_disabled_worker_and_legacy_queues_stay_untouched(setup,monkeypatch):
    client,store=setup;post(client)
    with store.transaction() as c:store.enqueue_email(c,template='payment_link',recipient='other@example.com',payload={'payment_url':'https://example.com'})
    sender=Sender()
    monkeypatch.setenv('INNEROS_COMMERCE_ROLE','backup_readonly')
    assert notices.process_batch(store,sender=sender)['skipped']
    assert not sender.calls
    monkeypatch.setenv('INNEROS_COMMERCE_ROLE','primary')
    notices.process_batch(store,sender=sender)
    assert len(sender.calls)==1 and store.list_pending_emails()[0]['recipient']=='other@example.com'


def test_changed_owner_is_blocked_and_missing_credentials_preserve_pending(setup,monkeypatch):
    client,store=setup;post(client)
    class Unconfigured(Sender):
        def configured(self):return False
    assert notices.process_batch(store,sender=Unconfigured())['error']=='smtp_not_configured'
    assert store._conn.execute('SELECT attempts FROM storefront_inquiry_notices').fetchone()[0]==0
    monkeypatch.setenv('INNEROS_COMMERCE_OWNER_EMAIL','changed@example.com')
    row=notices._claim(store)
    assert notices.SMTPNoticeSender().send(row)['status']=='blocked'


def test_smtp_tls_and_unknown_data_result(setup,monkeypatch):
    client,store=setup;post(client);row=notices._claim(store)
    monkeypatch.setenv('INNEROS_COMMERCE_NOTICE_SMTP_USERNAME','test-user')
    monkeypatch.setenv('INNEROS_COMMERCE_NOTICE_SMTP_PASSWORD','test-only-password')
    calls=[]
    class SMTP:
        def __init__(self,*args,**kw):calls.append(('connect',args))
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def ehlo(self):pass
        def starttls(self,*,context):assert context.check_hostname;calls.append(('tls',True))
        def login(self,*args):calls.append(('login',True))
        def send_message(self,msg):raise TimeoutError('must not be logged')
    monkeypatch.setattr(notices.smtplib,'SMTP',SMTP)
    result=notices.SMTPNoticeSender().send(row)
    assert result=={'status':'uncertain','error':'smtp_result_unknown'}
    assert [c[0] for c in calls]==['connect','tls','login']


def test_owner_configuration_recovers_a_saved_lead_and_retry_limit_is_bounded(setup,monkeypatch):
    client,store=setup
    monkeypatch.delenv('INNEROS_COMMERCE_OWNER_EMAIL')
    post(client)
    sender=Sender()
    assert not notices.process_batch(store,sender=sender)['ok'] and not sender.calls
    monkeypatch.setenv('INNEROS_COMMERCE_OWNER_EMAIL','info@innerchispa.us')
    notices.process_batch(store,sender=sender)
    assert len(sender.calls)==1
    post(client)
    store._conn.execute("UPDATE storefront_inquiry_notices SET attempts=7 WHERE status='pending'");store._conn.commit()
    notices.process_batch(store,sender=Sender('pending'))
    assert store._conn.execute("SELECT status,attempts FROM storefront_inquiry_notices WHERE attempts=8").fetchone()[:]==('failed',8)


def test_successful_data_is_not_retried_when_quit_disconnects(setup,monkeypatch):
    client,store=setup;post(client);row=notices._claim(store)
    monkeypatch.setenv('INNEROS_COMMERCE_NOTICE_SMTP_USERNAME','test-user')
    monkeypatch.setenv('INNEROS_COMMERCE_NOTICE_SMTP_PASSWORD','test-only-password')
    class SMTP:
        def __init__(self,*args,**kw):pass
        def __enter__(self):return self
        def __exit__(self,*args):raise notices.smtplib.SMTPServerDisconnected('QUIT failure')
        def ehlo(self):pass
        def starttls(self,**kw):pass
        def login(self,*args):pass
        def send_message(self,msg):return {}
    monkeypatch.setattr(notices.smtplib,'SMTP',SMTP)
    result=notices.SMTPNoticeSender().send(row)
    assert result['status']=='sent' and row['request_id'] in result['message_id']
