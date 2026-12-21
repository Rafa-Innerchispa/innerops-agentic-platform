"""Intel OPS supervisor memory, AG-61/62, REVIEW_REOPENED."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from inneros_core_runtime import ops_intel_supervisor as ois


def _fake_db():
    stores: dict[str, dict[str, dict]] = {}

    class _DB:
        def __getitem__(self, name: str):
            return col(name)

    db = _DB()

    def col(name: str):
        stores.setdefault(name, {})

        class _Col:
            def find_one(self, filt, *args, **kwargs):
                if "memory_id" in filt:
                    return stores[name].get(filt["memory_id"])
                if "task_id" in filt:
                    for doc in stores[name].values():
                        if doc.get("task_id") == filt["task_id"]:
                            if "status" in filt and doc.get("status") != filt["status"]:
                                continue
                            if "revision" in filt and doc.get("revision") != filt["revision"]:
                                continue
                            return doc
                if "idempotency_key" in filt:
                    for doc in stores[name].values():
                        if doc.get("idempotency_key") == filt["idempotency_key"]:
                            return doc
                return None

            def update_one(self, filt, upd, upsert=False):
                res = MagicMock(modified_count=0, upserted_id=None)
                if "memory_id" in filt:
                    mid = filt["memory_id"]
                    doc = stores[name].get(mid, {"memory_id": mid})
                    if "memory_revision" in filt and doc.get("memory_revision") != filt["memory_revision"]:
                        return res
                    patch = upd.get("$set", {})
                    doc.update(patch)
                    stores[name][mid] = doc
                    res.modified_count = 1
                if "task_id" in filt:
                    doc = self.find_one(filt)
                    if doc:
                        doc.update(upd.get("$set", {}))
                        res.modified_count = 1
                return res

            def insert_one(self, doc):
                key = doc.get("history_id") or doc.get("memory_id") or str(len(stores[name]))
                stores[name][key] = dict(doc)

        return _Col()

    db._stores = stores  # type: ignore[attr-defined]
    return db


def test_ag61_denies_false_pass_when_gate_fails():
    task = {"task_id": "ops_x", "task_class": "coding", "payload": {}}
    evidence = {"notes": "**NO COMPLETED** global"}
    out = ois.ag61_deterministic_audit(task, evidence)
    assert out["passed"] is False
    assert out["agent_id"] == "AG-61"


def test_ag62_flags_files_count_zero_discrepancy():
    task = {"task_id": "ops_fe48", "task_class": "coding", "payload": {}}
    evidence = {
        "commit_sha": "d" * 40,
        "verified_receipt": {
            "commit_sha": "d" * 40,
            "temporal_gate": {"files_count": 0, "passed": True},
        },
        "test_results": {"ok": True, "exit_code": 0},
    }
    with patch("inneros_core_runtime.ops_global_completion_gate.evaluate_global_completion", return_value={"ok": True, "certification": "COMPLETED_VERIFIED", "temporal_gate": {}}):
        adv = ois.ag62_independent_review_advisory(task, evidence=evidence)
    assert "files_count_zero_with_commit_sha_discrepancy" in adv["rubric"]["flags"]
    assert adv["recommended_verdict"] == "CHANGES_REQUIRED"


def test_memory_cas_conflict():
    db = _fake_db()
    mid = ois._memory_id("inneros-coordination", "ops_t", "primary")
    db._stores.setdefault(ois.MEMORY_COL, {})[mid] = {
        "memory_id": mid,
        "memory_revision": 2,
        "project_id": "inneros-coordination",
        "task_id": "ops_t",
        "decisions": [],
        "events": [],
        "source_refs": [],
    }
    with patch.object(ois.mongo_store, "get_db", return_value=db):
        with patch.object(ois, "_load_task", return_value={"task_id": "ops_t", "revision": 1, "payload": {}}):
            out = ois.upsert_supervisor_memory(
                project_id="inneros-coordination",
                task_id="ops_t",
                expected_memory_revision=1,
                incremental_summary="x",
            )
    assert out["ok"] is False
    assert out["error"] == "memory_revision_cas_conflict"


def test_reopen_requires_owner():
    out = ois.reopen_certification_review(
        "ops_fe48",
        reason="audit discrepancy",
        owner_authorized=False,
        expected_revision=55,
    )
    assert out["ok"] is False
    assert out["error"] == "owner_authorization_required"


def test_reopen_cas_same_task_id():
    db = _fake_db()
    db._stores.setdefault(ois.OPS_TASKS_COL, {})["t1"] = {
        "task_id": "ops_fe48",
        "status": "completed",
        "revision": 55,
        "review_reopen_count": 0,
        "related_project": "inneros-coordination",
        "verified_receipt": {"commit_sha": "d256c5a" + "0" * 32},
    }

    with patch.object(ois.mongo_store, "get_db", return_value=db):
        with patch.object(ois, "upsert_supervisor_memory", return_value={"ok": True}):
            with patch.object(ois, "_notify_chatgpt_review", return_value={"ok": True}):
                out = ois.reopen_certification_review(
                    "ops_fe48",
                    reason="files_count0 vs 5 files on d256c5a",
                    owner_authorized=True,
                    expected_revision=55,
                    actor="RAFAEL",
                )
    assert out["ok"] is True
    assert out["status"] == "verification"
    assert out["revision"] == 56
    assert db._stores[ois.CERT_HISTORY_COL]


def test_capabilities_registered():
    from inneros_core_runtime import capability_gateway as cg

    for cap_id in (
        "ops.supervisor.memory.get.v1",
        "ops.supervisor.memory.upsert.v1",
        "ops.review.run_independent.v1",
        "ops.review.submit_verdict.v1",
        "ops.review.reopen.v1",
    ):
        desc = cg.capability_describe(cap_id)
        assert desc["ok"] is True, cap_id