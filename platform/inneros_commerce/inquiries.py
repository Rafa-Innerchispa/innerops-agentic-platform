"""Public requests for a tailored proposal, independent of prices and orders."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

router = APIRouter()
PRODUCTS = {
    'brain': 'Second Brain', 'buildings': 'Access One', 'connect': 'InnerOS Connect',
    'cloud': 'Mini Cloud', 'creator': 'CreatorCore', 'web': 'Web Factory',
    'localai': 'Local AI', 'academy': 'AI Business Academy',
    'equipment': 'PC Doctor', 'hosting': 'Hosting & Domains', 'help': 'Ayuda para elegir',
}


class Inquiry(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    product: str = Field(max_length=30)
    channel: Literal['innerchispa', 'pcdoctor', 'creatorcore']
    language: Literal['es', 'en'] = 'es'
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=254, pattern=r'^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$')
    company: str = Field(default='', max_length=160)
    location: str = Field(default='', max_length=160)
    needs: str = Field(min_length=15, max_length=3000)
    consent: Literal[True]
    website: str = Field(default='', max_length=200)

    @field_validator('product')
    @classmethod
    def known_product(cls, value):
        if value not in PRODUCTS:
            raise ValueError('unknown_product')
        return value

    @field_validator('name', 'email', 'company', 'location', 'needs')
    @classmethod
    def no_control_characters(cls, value):
        if any(ord(c) < 32 and c not in '\n\t' for c in value):
            raise ValueError('invalid_control_character')
        return value


@router.post('/inquiries', status_code=201)
def submit_inquiry(body: Inquiry, request: Request):
    from inneros_commerce.api import get_service
    from inneros_commerce.catalog_admin import _write_guard
    # Also enforce these in apps that include this router without the middleware.
    _write_guard()
    origins = {f'https://{prefix}{domain}' for prefix in ('', 'www.') for domain in ('innerchispa.us', 'pcdoctor.ai', 'creatorcore.ai')}
    origins.add('https://commerce.innerchispa.us')
    origins.update(o.strip() for o in os.environ.get('INNEROS_COMMERCE_CORS_ORIGINS', '').split(',') if o.strip() and o.strip() != '*')
    if os.environ.get('INNEROS_COMMERCE_PLANE') != 'cloud':
        origins.update(('http://localhost:8765', 'http://127.0.0.1:8765'))
    if request.headers.get('origin') not in origins:
        raise HTTPException(403, 'origin_not_allowed')
    if body.website:
        raise HTTPException(422, 'invalid_request')
    store = get_service().store
    data = body.model_dump(mode='json', exclude={'website'})
    data['email'] = data['email'].lower()
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    now = datetime.now(timezone.utc)
    with store.transaction() as conn:
        old = conn.execute('SELECT reference,payload_hash FROM storefront_inquiries WHERE request_id=?', (str(body.request_id),)).fetchone()
        if old:
            if not secrets.compare_digest(old['payload_hash'], digest):
                raise HTTPException(409, 'request_changed_use_new_id')
            return {'ok': True, 'reference': old['reference'], 'status': 'received', 'duplicate': True}
        reference = 'ICQ-' + now.strftime('%Y%m%d') + '-' + secrets.token_hex(5).upper()
        conn.execute('''INSERT INTO storefront_inquiries
            (request_id,reference,payload_hash,product,channel,language,name,email,company,location,needs,consent_version,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (str(body.request_id), reference, digest, body.product, body.channel, body.language,
             body.name, data['email'], body.company, body.location, body.needs,
             'commerce-contact-v1', now.isoformat()))
        from inneros_commerce.inquiry_notices import enqueue
        enqueue(conn, str(body.request_id))
    return {'ok': True, 'reference': reference, 'status': 'received', 'duplicate': False}


def inbox(store):
    with store._lock:
        rows = store._conn.execute('''SELECT i.reference,i.product,i.channel,i.language,i.name,i.email,
            i.company,i.location,i.needs,i.status,i.created_at,
            COALESCE(n.status,'not_queued') AS notice_status,n.attempts AS notice_attempts,
            n.last_error AS notice_error,n.sent_at AS notice_sent_at
            FROM storefront_inquiries i LEFT JOIN storefront_inquiry_notices n USING(request_id)
            ORDER BY i.created_at DESC LIMIT 100''').fetchall()
    return [{**dict(row), 'product_name': PRODUCTS.get(row['product'], row['product'])} for row in rows]
