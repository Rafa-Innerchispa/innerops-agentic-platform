"""Tests for Dev Swarm reconciler-worker race fix, subtask branch chaining, and governed PR handoff."""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

from inneros_core_runtime import dev_swarm_scheduler as dss


class _FakeCollection:
    def __init__(self, docs: list[dict] | None = None) -> None:
        self.docs = [dict(d) for d in (docs or [])]

    def _matches(self, doc: dict, query: dict) -> bool:
        for k, v in query.items():
            if k == "$or":
                if not any(self._matches(doc, sub) for sub in v):
                    return False
                continue
            parts = k.split(".")
            cur = doc
            found = True
            for p in parts:
                if isinstance(cur, dict) and p in cur:
                    cur = cur[p]
                else:
                    found = False
                    cur = None
                    break
            if isinstance(v, dict):
                if "$in" in v:
                    if not found or cur not in v["$in"]:
                        return False
                elif "$nin" in v:
                    if found and cur in v["$nin"]:
                        return False
                elif "$exists" in v:
                    if bool(v["$exists"]) != found:
                        return False
                else:
                    if cur != v:
                        return False
            else:
                if not found or cur != v:
                    return False
        return True

    def find(self, query: dict, projection: dict | None = None):
        return [dict(d) for d in self.docs if self._matches(d, query)]

    def find_one(self, query: dict, projection: dict | None = None):
        for d in self.docs:
            if self._matches(d, query):
                return dict(d)
        return None

    def count_documents(self, query: dict) -> int:
        return len(self.find(query))

    def _apply_update(self, doc: dict, update: dict) -> None:
        for k, v in (update.get("$set") or {}).items():
            parts = k.split(".")
            cur = doc
            for p in parts[:-1]:
                if p not in cur or not isinstance(cur[p], dict):
                    cur[p] = {}
                cur = cur[p]
            cur[parts[-1]] = v
        for k in (update.get("$unset") or {}).keys():
            parts = k.split(".")
            cur = doc
            for p in parts[:-1]:
                if not isinstance(cur, dict) or p not in cur:
                    cur = None
                    break
                cur = cur[p]
            if isinstance(cur, dict):
                cur.pop(parts[-1], None)

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        for d in self.docs:
            if self._matches(d, query):
                self._apply_update(d, update)
                return mock.MagicMock(modified_count=1)
        if upsert:
            new_doc = dict(query)
            self._apply_update(new_doc, update)
            self.docs.append(new_doc)
            return mock.MagicMock(modified_count=1)
        return mock.MagicMock(modified_count=0)

    def update_many(self, query: dict, update: dict):
        count = 0
        for d in self.docs:
            if self._matches(d, query):
                self._apply_update(d, update)
                count += 1
        return mock.MagicMock(modified_count=count)


def test_reconciler_does_not_block_active_worker_on_in_flight_dispatch_budget_exhausted() -> None:
    """Regression: running worker on attempt 3/3 must NOT be invalidated mid-run."""
    now_iso = dss._now()
    workers_col = _FakeCollection(
        [
            {
                "task_id": "ops_health_in_flight",
                "worker_id": "worker_abc",
                "repo": "Rafa-Innerchispa/health-os",
                "branch": "local-agent/ops_health_in_flight-111111",
                "status": "running",
                "updated_at": now_iso,
                "last_heartbeat_at": now_iso,
                "executor": {"status": "running", "phase": "inference", "updated_at": now_iso},
            }
        ]
    )
    ops_col = _FakeCollection(
        [
            {
                "task_id": "ops_health_in_flight",
                "status": "in_progress",
                "owner": "dev_swarm",
                "assignee": "dev_swarm",
                "execution_lane": "local_dev_swarm",
                "repo": "Rafa-Innerchispa/health-os",
                "attempt_count": 3,
                "updated_at": now_iso,
            }
        ]
    )
    fake_db = {
        dss.WORKERS_COL: workers_col,
        dss.coordination_live.OPS_TASKS_COL: ops_col,
    }
    with mock.patch.object(dss, "_db", return_value=fake_db), mock.patch.object(
        dss, "_task_doc", side_effect=lambda tid: ops_col.find_one({"task_id": tid})
    ), mock.patch.object(
        dss, "_eligible_reason", return_value=(False, "dev_swarm_dispatch_budget_exhausted", "Rafa-Innerchispa/health-os")
    ), mock.patch.object(
        dss, "_reconcile_stale_ops_tasks", return_value=0
    ), mock.patch.object(
        dss.dev_swarm_dispatch_reconcile, "reconcile_launch_dispatch_gaps", return_value={"ok": True, "requeued": 0, "failed": 0, "actions": []}
    ), mock.patch.object(
        dss, "_expire_inactive_locks", return_value={"expired": 0, "preserved_active": 0}
    ):
        out = dss.reconcile_capacity_state(reason="scheduler_tick")

    assert out["invalid_route_workers_reconciled"] == 0
    assert workers_col.docs[0]["status"] == "running"
    assert ops_col.docs[0]["status"] == "in_progress"

    # Genuine non-development route must STILL be blocked by reconciler
    with mock.patch.object(dss, "_db", return_value=fake_db), mock.patch.object(
        dss, "_task_doc", side_effect=lambda tid: ops_col.find_one({"task_id": tid})
    ), mock.patch.object(
        dss, "_eligible_reason", return_value=(False, "non_development_ops_filtered", None)
    ), mock.patch.object(
        dss, "_reconcile_stale_ops_tasks", return_value=0
    ), mock.patch.object(
        dss, "_record_watchdog_anomaly_safe"
    ), mock.patch.object(
        dss.dev_swarm_dispatch_reconcile, "reconcile_launch_dispatch_gaps", return_value={"ok": True, "requeued": 0, "failed": 0, "actions": []}
    ), mock.patch.object(
        dss, "_expire_inactive_locks", return_value={"expired": 0, "preserved_active": 0}
    ):
        out2 = dss.reconcile_capacity_state(reason="scheduler_tick")

    assert out2["invalid_route_workers_reconciled"] == 1
    assert workers_col.docs[0]["status"] == "blocked"
    assert ops_col.docs[0]["status"] == "blocked"


def test_sync_ops_task_on_worker_pass_records_branch_commit_and_heals_stale_race_block() -> None:
    ops_col = _FakeCollection(
        [
            {
                "task_id": "ops_health_pass",
                "status": "blocked",
                "work_branch": None,
                "dev_swarm_last_skip_reason": "invalid_dev_swarm_route:dev_swarm_dispatch_budget_exhausted",
                "dev_swarm_last_skip_at": "2027-01-01T17:37:45+00:00",
                "blocker": "invalid_dev_swarm_route:dev_swarm_dispatch_budget_exhausted",
            }
        ]
    )
    fake_db = {dss.coordination_live.OPS_TASKS_COL: ops_col}
    dss._sync_ops_task_on_worker_pass(
        fake_db,
        task_id="ops_health_pass",
        branch="local-agent/ops_health_pass-f5a849",
        commit_sha="192066a",
        files_touched=["src/health_os/core.py", "tests/test_health_os.py"],
        now_iso="2027-01-01T17:38:04+00:00",
    )
    doc = ops_col.docs[0]
    assert doc["status"] == "in_progress"
    assert doc["work_branch"] == "local-agent/ops_health_pass-f5a849"
    assert doc["commit_head"] == "192066a"
    assert doc["dev_swarm_last_outcome"] == "PASS"
    assert "blocker" not in doc
    assert "dev_swarm_last_skip_reason" not in doc


def test_subtask_dependency_gating_and_shared_branch_worktree_reuse(tmp_path: Path) -> None:
    # 1. Dependency gating in _eligible_reason
    task_slice_2 = {
        "task_id": "ops_slice_2",
        "status": "proposed",
        "owner": "dev_swarm",
        "assignee": "dev_swarm",
        "task_class": "coding",
        "execution_lane": "local_dev_swarm",
        "repo": "Rafa-Innerchispa/health-os",
        "target_branch": "local-agent/ops_epic-chain",
        "depends_on_task_id": "ops_slice_1",
    }
    assert dss._task_target_branch(task_slice_2) == "local-agent/ops_epic-chain"
    assert dss._task_target_branch({"target_branch": "main"}) is None

    with mock.patch.object(dss, "_task_dependency_satisfied", return_value=False), mock.patch.object(
        dss.local_execution_plane, "repo_policy_status", return_value={"ok": True, "write_scope": "branch_only"}
    ):
        ok, reason, _ = dss._eligible_reason(task_slice_2)
    assert ok is False
    assert reason == "waiting_on_dependency:ops_slice_1"

    with mock.patch.object(dss, "_task_dependency_satisfied", return_value=True), mock.patch.object(
        dss.local_execution_plane, "repo_policy_status", return_value={"ok": True, "write_scope": "branch_only"}
    ):
        ok2, reason2, _ = dss._eligible_reason(task_slice_2)
    assert ok2 is True
    assert reason2 == "eligible"

    # 2. Real git worktree reuse across chained subtasks on the same branch
    src = tmp_path / "repo"
    wts = tmp_path / "worktrees"
    src.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=src, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@inneros.local"], cwd=src, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=src, check=True)
    (src / "README.md").write_text("# demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=src, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=src, check=True, capture_output=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=src, check=True, capture_output=True, text=True).stdout.strip()

    base_snapshot = {
        "source_path": str(src),
        "worktrees_path": str(wts),
        "base_sha": base_sha,
        "requested_base_ref": "main",
        "resolved_base_ref": "main",
        "profile": "python-tests",
        "allowed_paths": ["src", "tests"],
    }
    branch = "local-agent/ops_epic-chain"
    with mock.patch.object(dss.local_execution_plane, "report_evidence", return_value={"ok": True}):
        r1 = dss._fanout_create_worktree_from_base(
            repo="Rafa-Innerchispa/health-os",
            branch=branch,
            base_sha=base_sha,
            task_id="ops_slice_1",
            correlation_id="ops_epic",
            objective="Slice 1",
            base_snapshot=base_snapshot,
            reuse_existing_branch=True,
        )
        assert r1["ok"] is True
        wt_path = Path(r1["worktree"]["worktree"])
        (wt_path / "slice1.txt").write_text("from slice 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "slice1.txt"], cwd=wt_path, check=True)
        subprocess.run(["git", "commit", "-m", "feat: slice 1"], cwd=wt_path, check=True, capture_output=True)

        # Slice 2 reuses same worktree & branch on top of Slice 1's commit without base_sha_mismatch
        r2 = dss._fanout_create_worktree_from_base(
            repo="Rafa-Innerchispa/health-os",
            branch=branch,
            base_sha=base_sha,
            task_id="ops_slice_2",
            correlation_id="ops_epic",
            objective="Slice 2",
            base_snapshot=base_snapshot,
            reuse_existing_branch=True,
        )
    assert r2["ok"] is True
    assert r2["worktree"].get("reused_branch") is True
    assert (wt_path / "slice1.txt").exists()


def test_plan_atomic_subtasks_dry_run_chains_slices() -> None:
    with mock.patch.object(
        dss.local_execution_plane, "repo_policy_status", return_value={"ok": True, "write_scope": "branch_only"}
    ):
        plan = dss.plan_atomic_subtasks(
            parent_task_id="ops_ce93759f7dbc",
            repo="Rafa-Innerchispa/health-os",
            slices=[
                {"title": "Slice 1: encrypted vault", "checklist": ["Add Fernet vault"], "target_files": ["src/health_os/vault.py", "tests/test_vault.py"]},
                {"title": "Slice 2: PDF page indexer", "checklist": ["Add PDF page refs"], "target_files": ["src/health_os/pdf_importer.py", "tests/test_pdf_importer.py"]},
            ],
            auto_publish_draft_pr=True,
            dry_run=True,
        )
    assert plan["ok"] is True
    assert plan["target_branch"] == "local-agent/ops_ce93759f7dbc-chain"
    assert plan["count"] == 2
    assert plan["subtasks"][0]["depends_on_task_id"] is None
    assert plan["subtasks"][0]["auto_publish_draft_pr"] is False
    assert plan["subtasks"][1]["depends_on_task_id"] == "ops_ce93759f7dbc_slice_1"
    assert plan["subtasks"][1]["auto_publish_draft_pr"] is True


def test_publish_worker_branch_for_review_fail_closed_and_draft_pr() -> None:
    workers_col = _FakeCollection(
        [
            {
                "task_id": "ops_fail",
                "repo": "Rafa-Innerchispa/health-os",
                "branch": "local-agent/ops_fail-111111",
                "executor": {"outcome": "FAIL"},
            },
            {
                "task_id": "ops_pass",
                "repo": "Rafa-Innerchispa/health-os",
                "branch": "local-agent/ops_pass-222222",
                "executor": {"outcome": "PASS", "commit_head": "192066a", "files_touched": ["src/health_os/core.py"]},
            },
        ]
    )
    ops_col = _FakeCollection(
        [
            {"task_id": "ops_pass", "title": "Health OS core", "repo": "Rafa-Innerchispa/health-os", "base_ref": "main"},
        ]
    )
    fake_db = {dss.WORKERS_COL: workers_col, dss.coordination_live.OPS_TASKS_COL: ops_col}

    with mock.patch.object(dss, "_db", return_value=fake_db), mock.patch.object(
        dss, "_task_doc", side_effect=lambda tid: ops_col.find_one({"task_id": tid})
    ):
        denied = dss.publish_worker_branch_for_review("ops_fail", dry_run=True)
        assert denied["ok"] is False
        assert "worker_not_passed" in denied["error"]

        with mock.patch.object(
            dss.local_execution_plane, "push_branch", return_value={"ok": True, "dry_run": True, "head": "192066a"}
        ):
            preview = dss.publish_worker_branch_for_review("ops_pass", dry_run=True)
        assert preview["ok"] is True
        assert preview["dry_run"] is True
        assert preview["would_create_draft_pr"] is True

        gh_list = mock.MagicMock(returncode=0, stdout="[]", stderr="")
        gh_create = mock.MagicMock(returncode=0, stdout="https://github.com/Rafa-Innerchispa/health-os/pull/1\n", stderr="")
        with mock.patch.object(
            dss.local_execution_plane, "push_branch", return_value={"ok": True, "head": "192066a"}
        ), mock.patch.object(dss.subprocess, "run", side_effect=[gh_list, gh_create]):
            applied = dss.publish_worker_branch_for_review("ops_pass", create_draft_pr=True, dry_run=False)
        assert applied["ok"] is True
        assert applied["pr_url"] == "https://github.com/Rafa-Innerchispa/health-os/pull/1"
        assert applied["pr_number"] == 1
        assert applied["review_status"] == "awaiting_independent_review"
        assert ops_col.docs[0]["pr_url"] == "https://github.com/Rafa-Innerchispa/health-os/pull/1"
