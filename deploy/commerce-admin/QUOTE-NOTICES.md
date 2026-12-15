# Owner notices for storefront inquiries

The public inquiry transaction now creates one durable notice alongside the lead.
The worker backfills earlier saved inquiries and uses a unique request ID, a
SQLite transaction and a claim lease to prevent concurrent delivery. It does not
consume `commerce_email_outbox` or payment-link queues and does not send mail to
customers. Price, payment and Baires data are outside this worker.

Run a separate instance of the same Commerce image:

```
python -m inneros_commerce.inquiry_notices
```

Required worker configuration:

- `INNEROS_COMMERCE_NOTICE_ENABLED=true`
- Existing `INNEROS_COMMERCE_DB_PATH`, role/write flags and owner email.
- `INNEROS_COMMERCE_NOTICE_SMTP_USERNAME` and
  `INNEROS_COMMERCE_NOTICE_SMTP_PASSWORD`: a dedicated SMTP-only credential.
- `INNEROS_COMMERCE_NOTICE_SENDER=commerce@innerchispa.us`

The credential is stored encrypted in Owner Vault, then supplied through a
root-only env file outside the image/webroot. Do not deploy SMTP2GO's
administrative API key. The existing sender domain must be authenticated. SMTP
uses `mail.smtp2go.com:587`, mandatory STARTTLS with certificate/hostname checks.
No tracking, paid archive, new plan, MX change or other customer's relay is needed.

Only the configured owner receives the notification. Product, originating brand,
ICQ reference and needs are included. Reply-To is the requester's validated email
so the owner can reply manually. No automated reply to the requester is sent.

Definite transient failures retry with bounded exponential delay, at most eight
attempts. Authentication/configuration failures block the notice. A disconnect
while DATA might have been accepted, or an interrupted in-flight claim, is held
as uncertain rather than resent blindly. Reconcile that message with provider
activity before a manual retry. Transport errors and worker logs never include
secrets or inquiry bodies.

The owner inbox reports each notice state and a recent worker heartbeat. `sent`
means SMTP accepted the message, not that it reached the inbox or was read.
Actual delivery evidence comes from SMTP2GO Activity Search. Notification status
also does not imply that the inquiry has received a business response.

Deployment must preserve the current primary container and database backup, keep
the worker disabled for candidate tests, verify Baires container ID/start/restarts
and effective SHA, and only then start the dedicated worker. Roll back API and
worker together; retain previous containers and do not restore an old database
over newly received inquiries. Only known synthetic requests may be cleaned up.
