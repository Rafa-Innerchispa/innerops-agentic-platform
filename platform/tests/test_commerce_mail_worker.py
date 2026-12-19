from inneros_commerce import commerce_mail_worker as worker


class _Store:
    pass


def test_run_once_drains_inquiry_and_email_queues(monkeypatch):
    calls = []
    monkeypatch.setenv("INNEROS_COMMERCE_ROLE", "primary")
    monkeypatch.setenv("INNEROS_COMMERCE_WRITE_ENABLED", "true")

    def inquiry(store, *, limit):
        calls.append(("inquiry", store, limit))
        return {"ok": True, "counts": {"sent": 1}}

    def email(store, *, limit):
        calls.append(("email", store, limit))
        return {"ok": True, "sent": 2, "failed": 0}

    store = _Store()
    result = worker.run_once(
        store,
        inquiry_limit=3,
        email_limit=7,
        inquiry_processor=inquiry,
        email_processor=email,
    )
    assert calls == [("inquiry", store, 3), ("email", store, 7)]
    assert result == {
        "ok": True,
        "inquiry": {"ok": True, "counts": {"sent": 1}},
        "email": {"ok": True, "sent": 2, "failed": 0},
    }


def test_run_once_does_not_drain_outbox_when_readonly(monkeypatch):
    called = []
    monkeypatch.setenv("INNEROS_COMMERCE_ROLE", "backup_readonly")

    def email(store, *, limit):
        called.append(True)
        return {"ok": True}

    result = worker.run_once(
        _Store(),
        inquiry_processor=lambda store, *, limit: {"ok": False, "skipped": "readonly"},
        email_processor=email,
    )
    assert called == []
    assert result["email"] == {"ok": False, "skipped": "readonly_or_write_disabled"}
