"""Offline unit tests for targeted single-task OPS recovery (coordination.ops.recover_task.v1)."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from inneros_core_runtime import capability_gateway as cg
from inneros_core_runtime import ops_task_recovery as otr
from inneros_core_runtime import ops_headless_zombie_reconciler as ohz
from inneros_core_runtime import ops_worktree_policy as owp


class _FakeCol:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows: list[dict[str, Any]] = [deepcopy(r) for r in (rows or [])]

    def _matches(self, doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for k, v in filt.items():
            cur = doc.get(k)
            if isinstance(v, dict):
                if "$gt" in v and not (str(cur or "") > str(v["$gt"])):
                    return False
                if "$lte" in v and not (str(cur or "") <= str(v["$lte"])):
                    return False
                if "$ne" in v and cur == v["$ne"]:
                    return False
            elif cur != v:
                return False
        return True

    def find_one(self, filt: dict[str, Any], proj: dict[str, Any] | None = None) -> dict[str, Any] | None:
        for r in self.rows:
            if self._matches(r, filt):
                return deepcopy(r)
        return None

    def insert_one(self, doc: dict[str, Any]) -> None:
        self.rows.append(deepcopy(doc))

    def delete_one(self, filt: dict[str, Any]) -> None:
        for idx, r in enumerate(self.rows):
            if self._matches(r, filt):
                self.rows.pop(idx)
                return

    def delete_many(self, filt: dict[str, Any]) -> None:
        self.rows = [r for r in self.rows if not self._matches(r, filt)]

    def update_one(self, filt: dict[str, Any], update: dict[str, Any]) -> None:
        for r in self.rows:
            if self._matches(r, filt):
                if "$set" in update:
                    r.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        r[k] = int(r.get(k) or 0) + int(delta)
                return

    def find_one_and_update(
        self, filt: dict[str, Any], update: dict[str, Any], return_document: bool = True
    ) -> dict[str, Any] | None:
        for r in self.rows:
            if self._matches(r, filt):
                if "$set" in update:
                    r.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        r[k] = int(r.get(k) or 0) + int(delta)
                for k in update.get("$unset", {}):
                    r.pop(k, None)
                return deepcopy(r)
        return None


class _FakeDB(dict):
    def __init__(self, initial: dict[str, list[dict[str, Any]]] | None = None) -> None:
        super().__init__()
        for k, v in (initial or {}).items():
            self[k] = _FakeCol(v)

    def __getitem__(self, key: str) -> _FakeCol:
        if key not in self:
            self[key] = _FakeCol()
        return super().__getitem__(key)


def _orphan_task() -> dict[str, Any]:
    return {
        "task_id": "ops_1ecfd620b613",
        "workflow_id": "ops_task:ops_1ecfd620b613",
        "status": "worker_starting",
        "revision": 3,
        "repo": "mensajes/tareas",
        "run_id": "01a237a0-f244-79d7-a839-81aa31be794f",
        "assignee": "ralfia",
    }


def test_false_repo_slug_rejects_mensajes_tareas() -> None:
    assert owp.is_false_repo_slug("mensajes/tareas") is True
    assert owp.is_false_repo_slug("Rafa-Innerchispa/innerops-agentic-platform") is False


def test_recover_task_capability_registered_and_discoverable() -> None:
    desc = cg.capability_describe("coordination.ops.recover_task.v1")
    assert desc.get("ok") is True
    manifest = desc.get("capability") or desc.get("manifest") or {}
    assert manifest.get("capability_id") == "coordination.ops.recover_task.v1"
    assert manifest.get("required_scopes") == ["ralfia:write"]
    search = cg.capability_search("recover")
    ids = [c.get("capability_id") for c in search.get("capabilities", [])]
    assert "coordination.ops.recover_task.v1" in ids


def test_preflight_blocks_false_repo_slug_without_override() -> None:
    db = _FakeDB({otr.OPS_TASKS_COL: [_orphan_task()]})
    out = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=3,
        dry_run=True,
        db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "FAILED", "is_running": False},
    )
    assert out["ok"] is False
    assert out["error"] == "FALSE_REPO_SLUG"


def test_dry_run_preflight_passes_with_allowlisted_repo_override_and_no_mutation() -> None:
    db = _FakeDB({otr.OPS_TASKS_COL: [_orphan_task()]})
    out = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=3,
        dry_run=True,
        repo_override="Rafa-Innerchispa/innerops-agentic-platform",
        db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "FAILED", "is_running": False},
    )
    assert out["ok"] is True
    assert out["dry_run"] is True
    assert out["planned_transition"]["to_revision"] == 4
    # No mutation occurred
    stored = db[otr.OPS_TASKS_COL].find_one({"task_id": "ops_1ecfd620b613"})
    assert stored["revision"] == 3
    assert stored["status"] == "worker_starting"


def test_rejects_revision_mismatch_running_workflow_and_terminal_task() -> None:
    db = _FakeDB({otr.OPS_TASKS_COL: [_orphan_task()]})
    rev_err = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=99,
        dry_run=True,
        clear_invalid_repo=True,
        db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "FAILED", "is_running": False},
    )
    assert rev_err["ok"] is False and rev_err["error"] == "REVISION_MISMATCH"

    running_err = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=3,
        dry_run=True,
        clear_invalid_repo=True,
        db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "RUNNING", "is_running": True},
    )
    assert running_err["ok"] is False and running_err["error"] == "WORKFLOW_STILL_RUNNING"

    db_done = _FakeDB({otr.OPS_TASKS_COL: [{**_orphan_task(), "status": "completed"}]})
    term_err = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=3,
        dry_run=True,
        clear_invalid_repo=True,
        db=db_done,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "COMPLETED", "is_running": False},
    )
    assert term_err["ok"] is False and term_err["error"] == "TASK_TERMINAL"


def test_canonical_recovery_mutates_audits_dispatches_and_is_idempotent() -> None:
    db = _FakeDB({otr.OPS_TASKS_COL: [_orphan_task()]})
    dispatched: list[dict[str, Any]] = []

    def fake_start(doc: dict[str, Any]) -> dict[str, Any]:
        dispatched.append(deepcopy(doc))
        return {"ok": True, "workflow_id": doc["workflow_id"], "run_id": "run_recovered_001"}

    out = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=3,
        actor="antigravity",
        dry_run=False,
        idempotency_key="recover-ops-1ecfd620b613-v1",
        repo_override="Rafa-Innerchispa/innerops-agentic-platform",
        reason="Recover orphaned hydrating task caused by mensajes/tareas slug",
        db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "FAILED", "is_running": False},
        temporal_start_fn=fake_start,
    )
    assert out["ok"] is True
    assert out["dry_run"] is False
    assert out["from_revision"] == 3
    assert out["to_revision"] == 4
    assert out["new_run_id"] == "run_recovered_001"
    assert len(dispatched) == 1
    assert dispatched[0]["repo"] == "Rafa-Innerchispa/innerops-agentic-platform"
    assert db[otr.LOCKS_COL].rows == []  # Lock cleanly released
    assert len(db[otr.RECOVERY_AUDIT_COL].rows) == 1

    # Replay with same idempotency_key returns prior receipt without re-dispatching
    replay = otr.recover_single_ops_task(
        task_id="ops_1ecfd620b613",
        expected_revision=3,
        actor="antigravity",
        dry_run=False,
        idempotency_key="recover-ops-1ecfd620b613-v1",
        repo_override="Rafa-Innerchispa/innerops-agentic-platform",
        db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "FAILED", "is_running": False},
        temporal_start_fn=fake_start,
    )
    assert replay["ok"] is True
    assert replay["idempotent_replay"] is True
    assert len(dispatched) == 1


def test_recovery_clears_old_executor_but_preserves_owner_and_checkpoint() -> None:
    task = {**_orphan_task(), "status": "failed",
            "owner_authorized_at": "2026-12-27T02:51:44+00:00",
            "claim_token": "test-old-token", "claimed_at": "2026-12-27T02:51:44+00:00",
            "headless_execution_started_at": "2026-12-27T02:51:50+00:00",
            "headless_execution_finished_at": "2026-12-27T02:54:40+00:00",
            "headless_execution_pid": 123, "headless_last_result": {"completion_submitted": True},
            "candidate_evidence": {"commit_sha": "a"*40},
            "pending_temporal_completion": {"run_id": "old"},
            "worktree": "/test/wt", "evidence_required": ["objective tests"],
            "review_last_verdict": "CHANGES_REQUIRED"}
    db = _FakeDB({otr.OPS_TASKS_COL: [task]})
    dispatched = []
    def start(doc):
        dispatched.append(deepcopy(doc))
        return {"ok": True, "workflow_id": doc["workflow_id"], "run_id": "new-run"}
    out = otr.recover_single_ops_task(
        task_id=task["task_id"], expected_revision=3, actor="chatgpt",
        dry_run=False, idempotency_key="retry-fencing-test",
        repo_override="Rafa-Innerchispa/innerops-agentic-platform", db=db,
        temporal_probe_fn=lambda wf: {"checked": True, "status_name": "COMPLETED", "is_running": False},
        temporal_start_fn=start,
    )
    assert out["ok"] and out["new_run_id"] == "new-run"
    new = dispatched[0]
    for field in ("claim_token", "claimed_at", "headless_execution_started_at",
                  "headless_execution_finished_at", "headless_execution_pid",
                  "headless_last_result", "candidate_evidence", "pending_temporal_completion"):
        assert field not in new, field
    assert new["owner_authorized_at"] == task["owner_authorized_at"]
    assert new["worktree"] == task["worktree"]
    assert new["evidence_required"] == task["evidence_required"]
    assert new["review_last_verdict"] == "CHANGES_REQUIRED"
    prior = new["recovery_previous_attempt"]
    assert prior["commit_sha"] == "a"*40 and prior["run_id"] == task["run_id"]
    assert "claim_token" not in prior
    assert db[otr.RECOVERY_AUDIT_COL].rows[0]["previous_attempt"] == prior


def test_zombie_does_not_promote_previous_attempt_after_claim() -> None:
    task = {"status": "claimed", "assignee": "cursor",
            "claimed_at": "2026-12-27T03:03:24+00:00",
            "last_recovery": {"recovered_at": "2026-12-27T03:02:02+00:00"},
            "headless_execution_finished_at": "2026-12-27T02:54:40+00:00",
            "headless_last_result": {"completion_submitted": True}}
    assert ohz._is_zombie(task) == (False, "stale_headless_receipt_previous_attempt")
    task["headless_execution_finished_at"] = "2026-12-27T03:05:40+00:00"
    assert ohz._is_zombie(task) == (True, "headless_finished_status_stuck")
