"""Durable owner-only quote notices. Does not drain customer or payment queues."""
from __future__ import annotations

import json
import os
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from typing import Any

from inneros_commerce.inquiries import PRODUCTS


def _enabled() -> bool:
    return (
        os.environ.get('INNEROS_COMMERCE_NOTICE_ENABLED', '').lower() == 'true'
        and os.environ.get('INNEROS_COMMERCE_ROLE', 'primary').strip().lower() != 'backup_readonly'
        and os.environ.get('INNEROS_COMMERCE_WRITE_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')
    )


def _owner() -> str:
    value = os.environ.get('INNEROS_COMMERCE_OWNER_EMAIL', '').strip().lower()
    return value if re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', value) else ''


def enqueue(conn, inquiry_id: str) -> None:
    """Caller owns the inquiry transaction; a retry must not enqueue another notice."""
    owner = _owner()
    conn.execute('''INSERT OR IGNORE INTO storefront_inquiry_notices
        (request_id,recipient,status,created_at,next_attempt_at,last_error)
        VALUES(?,?,?,?,?,?)''', (inquiry_id, owner, 'pending' if owner else 'blocked',
        time.time(), time.time(), None if owner else 'owner_email_missing'))


def _claim(store) -> dict[str, Any] | None:
    now = time.time()
    token = secrets.token_hex(20)
    with store.transaction() as conn:
        # A killed SMTP process may already have sent DATA; never blindly resend it.
        conn.execute("""UPDATE storefront_inquiry_notices
            SET status='uncertain',last_error='interrupted_verify_delivery',lease_until=NULL
            WHERE status='sending' AND lease_until<?""", (now,))
        row = conn.execute("""SELECT n.*,i.reference,i.product,i.channel,i.language,
            i.name,i.email,i.company,i.location,i.needs,i.created_at AS inquiry_created_at
            FROM storefront_inquiry_notices n JOIN storefront_inquiries i USING(request_id)
            WHERE n.status='pending' AND n.attempts<8 AND n.next_attempt_at<=?
            ORDER BY n.created_at LIMIT 1""", (now,)).fetchone()
        if not row:
            return None
        conn.execute("""UPDATE storefront_inquiry_notices SET status='sending',
            claim_token=?,lease_until=?,attempts=attempts+1 WHERE request_id=?""",
            (token, now + 300, row['request_id']))
    return {**dict(row), 'claim_token': token, 'attempts': row['attempts'] + 1}


def _message(row) -> EmailMessage:
    sender = os.environ.get('INNEROS_COMMERCE_NOTICE_SENDER', 'commerce@innerchispa.us').strip()
    if not re.fullmatch(r'[^\s@<>]+@innerchispa\.us', sender):
        raise ValueError('sender_invalid')
    if not _owner() or row['recipient'] != _owner():
        raise ValueError('owner_recipient_changed')
    brand = {'innerchispa': 'InnerChispa', 'pcdoctor': 'PCDoctor.ai', 'creatorcore': 'CreatorCore'}[row['channel']]
    product = PRODUCTS[row['product']]
    msg = EmailMessage()
    msg['From'] = f'InnerChispa Commerce <{sender}>'
    msg['To'] = row['recipient']
    msg['Reply-To'] = row['email']
    msg['Subject'] = f'Nueva cotización · {product} · {brand} · {row["reference"]}'
    msg['Message-ID'] = f'<inquiry.{row["request_id"]}@innerchispa.us>'
    msg['X-Commerce-Reference'] = row['reference']
    msg['X-Commerce-Brand'] = row['channel']
    msg.set_content(
        f'Nueva solicitud de cotización\n\nReferencia: {row["reference"]}\n'
        f'Producto: {product}\nWeb de origen: {brand}\n'
        f'Fecha de recepción: {row["inquiry_created_at"]}\n\n'
        f'Nombre: {row["name"]}\nCorreo: {row["email"]}\n'
        f'Empresa: {row["company"] or "No indicada"}\nUbicación: {row["location"] or "No indicada"}\n\n'
        f'Qué necesita:\n{row["needs"]}\n\n'
        'Puedes responder a este correo para escribir al solicitante.\n'
        'Bandeja: https://accessone.innerchispa.us/api/commerce/admin/panel/\n'
        'Este aviso confirma la recepción de una solicitud; no confirma una venta ni un pago.\n'
    )
    return msg


class SMTPNoticeSender:
    @staticmethod
    def configured() -> bool:
        return bool(os.environ.get('INNEROS_COMMERCE_NOTICE_SMTP_USERNAME')
                    and os.environ.get('INNEROS_COMMERCE_NOTICE_SMTP_PASSWORD'))

    def send(self, row) -> dict[str, str]:
        try:
            message = _message(row)
        except (ValueError, KeyError):
            return {'status': 'blocked', 'error': 'recipient_or_sender_invalid'}
        stage = 'connect'
        try:
            with smtplib.SMTP('mail.smtp2go.com', 587, timeout=20) as smtp:
                smtp.ehlo()
                stage = 'tls'
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
                stage = 'auth'
                smtp.login(os.environ['INNEROS_COMMERCE_NOTICE_SMTP_USERNAME'],
                           os.environ['INNEROS_COMMERCE_NOTICE_SMTP_PASSWORD'])
                stage = 'data'
                refused = smtp.send_message(message)
                if refused:
                    return {'status': 'failed', 'error': 'recipient_refused'}
                # QUIT can fail after a successful DATA reply; DATA acceptance is sufficient.
                stage = 'accepted'
        except smtplib.SMTPAuthenticationError:
            return {'status': 'blocked', 'error': 'smtp_auth_failed'}
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused) as exc:
            codes = [v[0] for v in exc.recipients.values()] if isinstance(exc, smtplib.SMTPRecipientsRefused) else [exc.smtp_code]
            return {'status': 'pending' if all(c < 500 for c in codes) else 'failed', 'error': 'smtp_address_refused'}
        except smtplib.SMTPDataError as exc:
            return {'status': 'pending' if exc.smtp_code < 500 else 'failed', 'error': 'smtp_data_rejected'}
        except (OSError, smtplib.SMTPException):
            if stage != 'accepted':
                return {'status': 'uncertain' if stage == 'data' else 'pending', 'error': 'smtp_result_unknown' if stage == 'data' else 'smtp_connection_failed'}
        return {'status': 'sent', 'message_id': str(message['Message-ID'])}


def worker_state(store) -> dict[str, Any]:
    with store._lock:
        row = store._conn.execute("SELECT * FROM storefront_notice_worker WHERE id=1").fetchone()
    return {'running': bool(row and time.time() - row['heartbeat'] < 90),
            'configured': bool(row and row['configured']),
            'enabled': _enabled(), 'owner_email': _owner()}


def process_batch(store, *, sender=None, limit=10):
    sender = sender or SMTPNoticeSender()
    if not _enabled():
        return {'ok': False, 'skipped': 'notice_worker_disabled_or_readonly'}
    configured = bool(sender.configured() and _owner())
    with store.transaction() as conn:
        conn.execute("""INSERT INTO storefront_notice_worker(id,heartbeat,configured) VALUES(1,?,?)
            ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat,configured=excluded.configured""",
            (time.time(), int(configured)))
        # Recover inquiries committed before the mail service was enabled.
        for row in conn.execute("""SELECT i.request_id FROM storefront_inquiries i
                LEFT JOIN storefront_inquiry_notices n USING(request_id) WHERE n.request_id IS NULL""").fetchall():
            enqueue(conn, row['request_id'])
        if _owner():
            conn.execute("""UPDATE storefront_inquiry_notices SET recipient=?,status='pending',
                last_error=NULL,next_attempt_at=? WHERE status='blocked'
                AND recipient='' AND last_error='owner_email_missing'""", (_owner(), time.time()))
    if not configured:
        return {'ok': False, 'error': 'smtp_not_configured'}
    counts = {}
    for _ in range(min(max(limit, 1), 25)):
        row = _claim(store)
        if not row:
            break
        try:
            result = sender.send(row)
        except Exception:
            result = {'status': 'uncertain', 'error': 'sender_result_unknown'}
        status = result['status']
        if status not in ('sent', 'pending', 'failed', 'blocked', 'uncertain'):
            status = 'uncertain'
        if status == 'pending' and row['attempts'] >= 8:
            status = 'failed'
        with store.transaction() as conn:
            conn.execute("""UPDATE storefront_inquiry_notices SET status=?,last_error=?,
                smtp_message_id=?,sent_at=?,next_attempt_at=?,lease_until=NULL
                WHERE request_id=? AND claim_token=? AND status='sending'""",
                (status, result.get('error'), result.get('message_id'),
                 time.time() if status == 'sent' else None,
                 time.time() + min(3600, 30 * 2 ** row['attempts']),
                 row['request_id'], row['claim_token']))
        counts[status] = counts.get(status, 0) + 1
    return {'ok': True, 'counts': counts}


if __name__ == '__main__':
    import signal
    import threading
    from inneros_commerce.store import CommerceStore
    done = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    signal.signal(signal.SIGINT, lambda *_: done.set())
    store = CommerceStore(os.environ['INNEROS_COMMERCE_DB_PATH'])
    while not done.is_set():
        try:
            print(json.dumps(process_batch(store)), flush=True)
        except Exception:
            # Do not log credentials or request bodies.
            print(json.dumps({'ok': False, 'error': 'notice_worker_failed'}), flush=True)
        done.wait(10)
