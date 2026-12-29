"""Pure Temporal Workflow Definition for InnerOS Tasks.

Deterministic workflow code: coordinates validation, worktree, LangGraph
Actor-Critic agent execution in Docker sandbox, strict gated verification,
and completion evidence or Circuit Breaker transitions to PENDING_HUMAN_REVIEW.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from inneros_core_runtime.temporal_activities import (
        activity_validate_envelope,
        activity_resolve_execution_binding,
        activity_hydrate_worktree,
        activity_execute_agent_graph,
        activity_sync_mongo_mirror,
        activity_publish_nats_event,
        activity_validate_completion_gate,
        activity_schedule_ops_remediation,
        activity_durable_supervisor_review,
    )

_GATE_RECOVERABLE_MARKERS = (
    "execution_node_mismatch",
    "pending_temporal_completion",
    "required evidence missing",
)
_MAX_DURABLE_ATTEMPTS = 3

STANDARD_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_attempts=3,
    maximum_interval=timedelta(seconds=30),
    non_retryable_error_types=[
        "CIRCUIT_BREAKER_PENDING_HUMAN_REVIEW",
        "TASK_TERMINAL",
        "TASK_NOT_ASSIGNED",
        "STALE_TASK_REVISION",
        "VERIFICATION_FAILED_NO_COMPLETION",
    ],
)


@workflow.defn
class OpsTaskWorkflow:
    def __init__(self) -> None:
        self.status = "queued"
        self.phase = "init"
        self.approved = True
        self.cancelled = False
        self.cancel_reason = ""
        self.evidence: Dict[str, Any] = {}
        self.attempt = 1
        self.last_heartbeat: Dict[str, Any] = {}
        self.worker_id = ""
        self.provider = ""
        self.candidate_result = ""
        self.cursor_handoff: Dict[str, Any] = {}
        self.cursor_completion: Dict[str, Any] = {}
        self.review_retry_authorized = False
        self.review_resume_token = ""

    async def _wait_review_retry_authorization(
        self,
        envelope_dict: Dict[str, Any],
        *,
        review_out: Dict[str, Any],
    ) -> bool:
        """Block workflow until owner authorizes retry on same task_id (Mongo + signal)."""
        self.phase = "awaiting_review_retry"
        self.status = "changes_required"
        self.evidence = {
            **self.evidence,
            "awaiting_review_retry_at": workflow.now().isoformat(),
            "supervisor_review": review_out,
        }
        await workflow.execute_activity(
            activity_sync_mongo_mirror,
            args=[envelope_dict, "changes_required", self.evidence],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        self.review_retry_authorized = False
        got = await workflow.wait_condition(
            lambda: bool(self.review_retry_authorized),
            timeout=timedelta(days=14),
        )
        if not got:
            self.status = "pending_human_review"
            self.phase = "review_retry_timeout"
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "pending_human_review", self.evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return False
        self.review_retry_authorized = False
        self.phase = "review_retry_resuming"
        self.status = "in_progress"
        return True

    async def _finalize_agent_result(
        self,
        envelope_dict: Dict[str, Any],
        agent_res: Dict[str, Any],
    ) -> Dict[str, Any]:
        self.phase = "verification"
        self.status = "verification"
        gate_res = await workflow.execute_activity(
            activity_validate_completion_gate,
            args=[envelope_dict, agent_res],
            start_to_close_timeout=timedelta(seconds=45),
            retry_policy=STANDARD_RETRY_POLICY,
        )

        if not gate_res.get("passed"):
            err_blob = " ".join(
                [str(gate_res.get("error") or "")]
                + [str(x) for x in (gate_res.get("reasons") or [])]
            ).lower()
            if any(marker in err_blob for marker in _GATE_RECOVERABLE_MARKERS):
                for wait_s in (12, 22, 35):
                    await workflow.sleep(timedelta(seconds=wait_s))
                    gate_res = await workflow.execute_activity(
                        activity_validate_completion_gate,
                        args=[envelope_dict, agent_res],
                        start_to_close_timeout=timedelta(seconds=45),
                        retry_policy=STANDARD_RETRY_POLICY,
                    )
                    if gate_res.get("passed"):
                        break

        review_res = await workflow.execute_activity(
            activity_durable_supervisor_review,
            args=[envelope_dict, {**(agent_res or {}), "gate_verification": gate_res}, self.attempt],
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        if str(review_res.get("status") or "").lower() == "changes_required" and self.attempt < _MAX_DURABLE_ATTEMPTS:
            if await self._wait_review_retry_authorization(envelope_dict, review_out=review_res):
                return {"status": "_workflow_retry", "attempt": self.attempt, "review": review_res}

        if not gate_res.get("passed"):
            task_id = str(envelope_dict.get("task_id") or "")
            if task_id:
                await workflow.execute_activity(
                    activity_schedule_ops_remediation,
                    args=[task_id, "gate_denied", 8],
                    start_to_close_timeout=timedelta(seconds=20),
                    retry_policy=STANDARD_RETRY_POLICY,
                )
            self.status = "failed"
            self.phase = "verification_failed"
            self.evidence = {
                "failed_at": workflow.now().isoformat(),
                "workflow_id": workflow.info().workflow_id,
                "run_id": workflow.info().run_id,
                "verification_error": gate_res.get("error", "Verification criteria not met"),
                "agent_result": agent_res,
            }
            await workflow.execute_activity(
                activity_publish_nats_event,
                args=["task.failed", envelope_dict, "failed", self.evidence],
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "failed", self.evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return {"status": "failed", "evidence": self.evidence}

        self.status = "completed"
        self.phase = "completed"
        self.evidence = {
            "completed_at": workflow.now().isoformat(),
            "workflow_id": workflow.info().workflow_id,
            "run_id": workflow.info().run_id,
            "agent_result": agent_res,
            "gate_verification": gate_res,
        }
        await workflow.execute_activity(
            activity_publish_nats_event,
            args=["task.completed", envelope_dict, "completed", self.evidence],
            start_to_close_timeout=timedelta(seconds=15),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        await workflow.execute_activity(
            activity_sync_mongo_mirror,
            args=[envelope_dict, "completed", self.evidence],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        return {"status": "completed", "evidence": self.evidence}

    async def _run_cursor_interactive_path(
        self,
        envelope_dict: Dict[str, Any],
        binding_res: Dict[str, Any],
        val_res: Dict[str, Any],
    ) -> Dict[str, Any]:
        self.phase = "awaiting_cursor_handoff"
        self.status = str(binding_res.get("status") or "awaiting_cursor_claim")
        self.evidence = {"execution_binding": binding_res, "validated": val_res}
        await workflow.wait_condition(
            lambda: bool(self.cursor_handoff.get("claim_token")),
            timeout=timedelta(days=7),
        )
        if not self.cursor_handoff.get("claim_token"):
            self.status = "failed"
            self.phase = "cursor_handoff_timeout"
            timeout_evidence = {**self.evidence, "error": "cursor_handoff_timeout"}
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "failed", timeout_evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return {"status": "failed", "error": "cursor_handoff_timeout", "evidence": timeout_evidence}

        envelope_dict = {**envelope_dict, **self.cursor_handoff}
        self.status = "claimed"
        self.phase = "cursor_interactive"
        await workflow.execute_activity(
            activity_sync_mongo_mirror,
            args=[envelope_dict, "claimed", {"cursor_handoff": self.cursor_handoff}],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )

        await workflow.wait_condition(
            lambda: bool(self.cursor_completion.get("submitted")),
            timeout=timedelta(days=7),
        )
        if not self.cursor_completion.get("submitted"):
            self.status = "failed"
            self.phase = "cursor_completion_timeout"
            timeout_evidence = {**self.evidence, "error": "cursor_completion_timeout"}
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "failed", timeout_evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return {"status": "failed", "error": "cursor_completion_timeout", "evidence": timeout_evidence}

        completion_status = str(self.cursor_completion.get("status") or "").lower()
        completion_evidence = dict(self.cursor_completion.get("evidence") or {})
        agent_res = dict(self.cursor_completion.get("agent_result") or {})
        if completion_status == "partial":
            self.status = "partial"
            self.phase = "partial"
            self.evidence = {
                **completion_evidence,
                "partial_at": workflow.now().isoformat(),
                "workflow_id": workflow.info().workflow_id,
                "run_id": workflow.info().run_id,
                "agent_result": agent_res,
                "phased_delivery": completion_evidence.get("phased_delivery"),
            }
            await workflow.execute_activity(
                activity_publish_nats_event,
                args=["task.partial", envelope_dict, "partial", self.evidence],
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "partial", self.evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return {"status": "partial", "evidence": self.evidence}
        if completion_status in {"failed", "blocked"}:
            agent_res.setdefault("blocked", True)
        return await self._finalize_agent_result(envelope_dict, agent_res)

    @workflow.run
    async def run(self, envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
        self.phase = "validation"
        self.status = "dispatched"
        self.attempt = 1

        # 1. Validate envelope and protocol
        val_res = await workflow.execute_activity(
            activity_validate_envelope,
            envelope_dict,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )

        binding_res = await workflow.execute_activity(
            activity_resolve_execution_binding,
            envelope_dict,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        if not binding_res.get("allowed"):
            blocked_status = str(binding_res.get("status") or "waiting_for_binding")
            self.status = blocked_status
            self.phase = "execution_binding_blocked"
            self.evidence = {"execution_binding": binding_res, "validated": val_res}
            await workflow.execute_activity(
                activity_publish_nats_event,
                args=["task.blocked", envelope_dict, blocked_status, self.evidence],
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, blocked_status, self.evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            handoff_errors = {
                "cursor_claim_required",
                "codex_claim_required",
                "interactive_handoff_pending",
            }
            handoff_errors |= {f"{p}_claim_required" for p in ("antigravity", "gemini", "chatgpt", "meta")}
            handoff_statuses = {
                "awaiting_cursor_claim",
                "awaiting_codex_claim",
                "awaiting_antigravity_claim",
                "awaiting_gemini_claim",
                "awaiting_chatgpt_claim",
                "awaiting_meta_claim",
                "awaiting_ide_claim",
                "waiting_for_binding",
                "claimed",
                "in_progress",
                "verification",
            }
            if blocked_status in handoff_statuses or binding_res.get("error") in handoff_errors:
                return await self._run_cursor_interactive_path(envelope_dict, binding_res, val_res)
            return {"status": blocked_status, "execution_binding": binding_res, "validated": val_res}

        # 2. Publish dispatched event & mirror to Mongo
        await workflow.execute_activity(
            activity_publish_nats_event,
            args=["task.dispatched", envelope_dict, "dispatched", {"attempt": self.attempt}],
            start_to_close_timeout=timedelta(seconds=15),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        await workflow.execute_activity(
            activity_sync_mongo_mirror,
            args=[envelope_dict, "dispatched", {"phase": "dispatched", "attempt": self.attempt}],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )

        # 3. Worker admission pending — do not mark authoritative running without a lease.
        lane = str(envelope_dict.get("execution_lane") or "").lower()
        self.worker_id = envelope_dict.get("preferred_provider") or envelope_dict.get("assignee") or "dev_swarm_worker"
        self.provider = envelope_dict.get("preferred_provider") or "local"
        if lane in {"local_dev_swarm", "dev_swarm", "internal"}:
            self.status = "worker_starting"
            self.phase = "worktree_hydration"
            mirror_status = "worker_starting"
        else:
            self.status = "running"
            self.phase = "worktree_hydration"
            mirror_status = "running"

        await workflow.execute_activity(
            activity_publish_nats_event,
            args=[f"task.{mirror_status}", envelope_dict, mirror_status, {
                "worker_id": self.worker_id,
                "provider": self.provider,
                "workflow_id": workflow.info().workflow_id,
                "run_id": workflow.info().run_id,
                "attempt": self.attempt,
            }],
            start_to_close_timeout=timedelta(seconds=15),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        await workflow.execute_activity(
            activity_sync_mongo_mirror,
            args=[envelope_dict, mirror_status, {
                "phase": "hydrating",
                "worker_id": self.worker_id,
                "provider": self.provider,
                "workflow_id": workflow.info().workflow_id,
                "run_id": workflow.info().run_id,
                "attempt": self.attempt,
            }],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )

        # 4. Hydrate worktree (mirror hydration failures to Mongo so task is never orphaned)
        try:
            wt = await workflow.execute_activity(
                activity_hydrate_worktree,
                envelope_dict,
                start_to_close_timeout=timedelta(seconds=60),
                retry_policy=STANDARD_RETRY_POLICY,
            )
        except ActivityError as ae:
            self.status = "failed"
            self.phase = "worktree_hydration_failed"
            self.evidence = {
                "failed_at": workflow.now().isoformat(),
                "workflow_id": workflow.info().workflow_id,
                "run_id": workflow.info().run_id,
                "hydration_error": str(ae),
                "attempt": self.attempt,
            }
            await workflow.execute_activity(
                activity_publish_nats_event,
                args=["task.failed", envelope_dict, "failed", self.evidence],
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "failed", self.evidence],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return {"status": "failed", "error": "worktree_hydration_failed", "evidence": self.evidence}

        # 5. Check for cancellation
        if self.cancelled:
            self.status = "cancelled"
            await workflow.execute_activity(
                activity_publish_nats_event,
                args=["task.cancelled", envelope_dict, "cancelled", {"reason": self.cancel_reason}],
                start_to_close_timeout=timedelta(seconds=15),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            await workflow.execute_activity(
                activity_sync_mongo_mirror,
                args=[envelope_dict, "cancelled", {"reason": self.cancel_reason}],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STANDARD_RETRY_POLICY,
            )
            return {"status": "cancelled", "reason": self.cancel_reason}

        # 6. Run LangGraph / Agent Execution
        self.phase = "agent_execution"
        while self.attempt <= _MAX_DURABLE_ATTEMPTS:
            try:
                agent_res = await workflow.execute_activity(
                    activity_execute_agent_graph,
                    args=[envelope_dict, wt],
                    start_to_close_timeout=timedelta(seconds=300),
                    heartbeat_timeout=timedelta(seconds=60),
                    retry_policy=STANDARD_RETRY_POLICY,
                )
            except ActivityError as ae:
                self.status = "pending_human_review"
                self.phase = "circuit_breaker"
                self.evidence = {
                    "failed_at": workflow.now().isoformat(),
                    "workflow_id": workflow.info().workflow_id,
                    "run_id": workflow.info().run_id,
                    "circuit_breaker_reason": str(ae),
                    "review_required": True,
                }
                await workflow.execute_activity(
                    activity_publish_nats_event,
                    args=["circuit_breaker.triggered", envelope_dict, "pending_human_review", self.evidence],
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=STANDARD_RETRY_POLICY,
                )
                await workflow.execute_activity(
                    activity_sync_mongo_mirror,
                    args=[envelope_dict, "pending_human_review", self.evidence],
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=STANDARD_RETRY_POLICY,
                )
                return {"status": "pending_human_review", "evidence": self.evidence}

            fin = await self._finalize_agent_result(envelope_dict, agent_res)
            if str(fin.get("status") or "") == "_workflow_retry":
                self.attempt += 1
                self.phase = "agent_execution"
                self.status = "in_progress"
                wt = await workflow.execute_activity(
                    activity_hydrate_worktree,
                    envelope_dict,
                    start_to_close_timeout=timedelta(seconds=60),
                    retry_policy=STANDARD_RETRY_POLICY,
                )
                continue
            return fin

        self.status = "pending_human_review"
        self.phase = "durable_attempts_exhausted"
        self.evidence = {
            **self.evidence,
            "max_attempts": _MAX_DURABLE_ATTEMPTS,
            "exhausted_at": workflow.now().isoformat(),
        }
        await workflow.execute_activity(
            activity_sync_mongo_mirror,
            args=[envelope_dict, "pending_human_review", self.evidence],
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STANDARD_RETRY_POLICY,
        )
        return {"status": "pending_human_review", "evidence": self.evidence, "error": "durable_attempts_exhausted"}

    @workflow.signal
    def cursor_claim_handoff(self, payload: Dict[str, Any]) -> None:
        self.cursor_handoff = dict(payload or {})

    @workflow.signal
    def cursor_execution_complete(self, payload: Dict[str, Any]) -> None:
        self.cursor_completion = dict(payload or {})
        self.cursor_completion["submitted"] = True

    @workflow.signal
    def heartbeat(self, hb_dict: Dict[str, Any]) -> None:
        self.last_heartbeat = hb_dict

    @workflow.signal
    def record_candidate_result(self, res_dict: Dict[str, Any]) -> None:
        self.candidate_result = res_dict.get("result", "")
        if res_dict.get("evidence"):
            self.evidence.update(res_dict.get("evidence"))

    @workflow.signal
    def approve(self, approval_payload: Dict[str, Any]) -> None:
        self.approved = True

    @workflow.signal
    def cancel(self, reason: str) -> None:
        self.cancelled = True
        self.cancel_reason = reason

    @workflow.signal
    def review_retry_authorized(self, payload: Dict[str, Any]) -> None:
        data = dict(payload or {})
        token = str(data.get("resume_token") or "")
        if self.review_resume_token and token and token != self.review_resume_token:
            return
        if token:
            self.review_resume_token = token
        self.review_retry_authorized = True

    @workflow.query
    def get_status(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "phase": self.phase,
            "attempt": self.attempt,
            "worker_id": self.worker_id,
            "provider": self.provider,
            "candidate_result": self.candidate_result,
            "last_heartbeat": self.last_heartbeat,
            "approved": self.approved,
            "cancelled": self.cancelled,
            "evidence": self.evidence,
        }
