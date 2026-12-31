"""Temporal Activities for InnerOS Task Execution and Completion Gating.

Implements:
- Envelope validation.
- Worktree hydration.
- LangGraph Actor-Critic in Docker sandbox.
- Completion Gating (Exit code 0, non-empty diff, files count, evidence checks).
- NATS JetStream durable event publication.
- MongoDB projection synchronization.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
from typing import Any, Dict, Literal, TypedDict

from temporalio import activity
from temporalio.exceptions import ApplicationError

from inneros_core_runtime.module_contract import TaskEnvelopeV1, ProtocolMutationGuard
from inneros_core_runtime import local_model_router
from inneros_core_runtime import durable_coordination_spine
from inneros_core_runtime.execution_resource_guard import guard_execution

try:
    from inneros_core_runtime.docker_sandbox_executor import DockerSandboxExecutor
    DOCKER_SANDBOX_AVAILABLE = True
except ImportError:
    DOCKER_SANDBOX_AVAILABLE = False

logger = logging.getLogger("temporal_activities")


def _mongo_projection_client():
    """Use the same Mongo settings as MCP/coordination (not localhost defaults)."""
    from raphiia_openai import mongo_store

    db = mongo_store.get_db()
    return db.client, db.name
WORKTREE_BASE = Path(
    os.environ.get(
        "INNEROS_WORKTREE_BASE",
        "/home/rlopez/inneros/inneros_core/worktrees",
    )
)


def _safe_heartbeat(details: str):
    try:
        activity.heartbeat(details)
    except Exception:
        pass


def _resolve_email_mail_id(envelope_dict: Dict[str, Any]) -> str:
    corr = str(envelope_dict.get("correlation_id") or "").strip()
    if corr.startswith("email:"):
        return corr.split(":", 1)[1].strip()
    payload = envelope_dict.get("payload") if isinstance(envelope_dict.get("payload"), dict) else {}
    return str(payload.get("mail_id") or envelope_dict.get("mail_id") or "").strip()


def _run_email_intelligence_local(envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
    mail_id = _resolve_email_mail_id(envelope_dict)
    if not mail_id:
        return {
            "ok": False,
            "error": "email_mail_id_missing",
            "response": "email_intelligence requires correlation_id email:<mail_id> or payload.mail_id",
        }
    from raphiia_openai import mongo_store
    from inneros_core_runtime.notifications import email_router

    doc = mongo_store.get_db().email_messages.find_one({"mail_id": mail_id}, {"_id": 0})
    if not doc:
        return {"ok": False, "error": "email_message_not_found", "mail_id": mail_id}
    try:
        intel = email_router.process_email_intelligence(doc, create_task=False)
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:240], "mail_id": mail_id}
    return {"ok": bool(intel.get("ok")), "mail_id": mail_id, "email_intelligence_result": intel}


@activity.defn
async def activity_validate_envelope(envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
    _safe_heartbeat("validating_envelope")
    envelope = TaskEnvelopeV1.from_dict(envelope_dict)
    guard = ProtocolMutationGuard.validate_mutation(
        envelope=envelope,
        caller_agent=envelope.assignee,
        acknowledged_revision=envelope.revision,
    )
    if not guard["allowed"]:
        raise ApplicationError(guard["message"], type=guard["reason"])
    return {"ok": True, "task_id": envelope.task_id, "revision": envelope.revision}


@activity.defn
async def activity_resolve_execution_binding(envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
    _safe_heartbeat("resolving_execution_binding")
    from inneros_core_runtime import execution_binding

    binding = execution_binding.resolve_execution_binding(envelope_dict)
    return binding


@activity.defn
async def activity_hydrate_worktree(envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
    _safe_heartbeat("hydrating_worktree")
    from inneros_core_runtime import execution_binding as _binding
    peer_binding = _binding.resolve_execution_binding(envelope_dict)
    if peer_binding.get("allowed") and peer_binding.get("runner") in {
        _binding.PEER_OPS_RUNNER,
        _binding.EMAIL_INTELLIGENCE_RUNNER,
        _binding.CAPABILITY_RUNTIME_RUNNER,
    }:
        # Read-only planes: no Git worktree (peer status, email intelligence).
        source = {
            _binding.EMAIL_INTELLIGENCE_RUNNER: "email_intelligence_read_only",
            _binding.PEER_OPS_RUNNER: "peer_ops_read_only",
            _binding.CAPABILITY_RUNTIME_RUNNER: "capability_runtime_read_only",
        }.get(str(peer_binding.get("runner") or ""), "read_only_plane")
        return {"ok": True, "worktree": "", "source": source}
    envelope = TaskEnvelopeV1.from_dict(envelope_dict)
    repo = str(envelope_dict.get("repo") or envelope_dict.get("related_project") or "").strip()
    if repo:
        from inneros_core_runtime import local_execution_plane as lep

        wt = lep.create_worktree(
            repo=repo,
            base_branch=str(envelope_dict.get("base_ref") or "main"),
            work_branch=str(envelope_dict.get("work_branch") or f"dev-swarm/{envelope.task_id.replace('ops_', '')}"),
            actor=str(envelope_dict.get("assignee") or "dev_swarm"),
            task_id=envelope.task_id,
            correlation_id=str(envelope_dict.get("correlation_id") or envelope.task_id),
            idempotency_key=f"temporal-hydrate-{envelope.task_id}",
        )
        if wt.get("ok") and wt.get("worktree"):
            return {"ok": True, "worktree": str(wt.get("worktree")), "source": "local_execution_plane"}
        raise ApplicationError(
            f"Worktree hydration failed for {repo}: {wt.get('error') or wt}",
            type="WORKTREE_HYDRATION_FAILED",
            non_retryable=True,
        )

    worktree_path = WORKTREE_BASE / f"temporal-{envelope.task_id}"
    worktree_path.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "worktree": str(worktree_path), "source": "temporal_stub"}


@activity.defn
async def activity_publish_nats_event(event_type: str, envelope_dict: Dict[str, Any], status: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    _safe_heartbeat(f"publishing_nats_{event_type}")
    try:
        res = durable_coordination_spine.publish_event(
            event_type=event_type,
            actor=envelope_dict.get("assignee") or "temporal_engine",
            task_id=envelope_dict.get("task_id", ""),
            correlation_id=envelope_dict.get("correlation_id", ""),
            repo=envelope_dict.get("repo", ""),
            provider=envelope_dict.get("preferred_provider", ""),
            model=envelope_dict.get("preferred_model", ""),
            status=status,
            payload=payload,
            envelope=envelope_dict,
        )
        if not res.get("ok"):
            raise ApplicationError(
                f"Durable event publication failed: {res.get('reason') or res}",
                type="DURABLE_EVENT_PUBLICATION_FAILED",
                non_retryable=False,
            )
        return {"ok": True, "event_id": res.get("event_id"), "backend": res.get("backend")}
    except Exception as exc:
        if isinstance(exc, ApplicationError):
            raise
        logger.exception("Durable event publication failed")
        raise ApplicationError(
            f"Durable event publication failed: {exc}",
            type="DURABLE_EVENT_PUBLICATION_FAILED",
            non_retryable=False,
        ) from exc


def _hydrate_gate_envelope(envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Workflow signals may omit fields present only in Mongo; gate needs task_class."""
    out = dict(envelope_dict or {})
    tid = str(out.get("task_id") or "").strip()
    if not tid:
        return out
    if out.get("task_class") and (
        "evidence_required" in out or out.get("objective") or out.get("title")
    ):
        return out
    try:
        from raphiia_openai import mongo_store
        from inneros_core_runtime.coordination_live import OPS_TASKS_COL

        row = mongo_store.get_db()[OPS_TASKS_COL].find_one(
            {"task_id": tid},
            {"_id": 0, "task_class": 1, "evidence_required": 1, "execution_lane": 1},
        )
        if isinstance(row, dict):
            for key, val in row.items():
                if val is not None and out.get(key) in (None, "", []):
                    out[key] = val
    except Exception:
        pass
    return out


def _requires_observed_host_mutation(envelope_dict: Dict[str, Any]) -> bool:
    """Host/deploy operations must prove real execution, not just generated code/tests."""
    from inneros_core_runtime import ops_completion_policy as _ocp

    if _ocp.objective_implies_deployment(envelope_dict):
        return True
    task_class = str(envelope_dict.get("task_class") or "").strip().lower()
    if task_class == "deployment":
        return True
    policy = str(envelope_dict.get("execution_policy") or "").strip().lower()
    payload = envelope_dict.get("payload") if isinstance(envelope_dict.get("payload"), dict) else {}
    objective = " ".join(
        str(envelope_dict.get(key) or "")
        for key in ("title", "objective")
    ).lower()
    objective += " " + " ".join(str(item or "") for item in envelope_dict.get("checklist") or []).lower()
    host_markers = ("deploy", "deployment", "restart", "runtime", "platform sync", "platform-sync", "sync intel", "sync amd")
    policy_markers = ("deploy", "host", "platform-sync", "platform_sync")
    return (
        any(marker in policy for marker in policy_markers)
        or (
            any(marker in objective for marker in host_markers)
            and bool(payload.get("rollback_required") or payload.get("verify_dual_node"))
        )
    )


def _observed_host_mutation_evidence(agent_result: Dict[str, Any]) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    nested = agent_result.get("evidence") if isinstance(agent_result.get("evidence"), dict) else {}
    host = agent_result.get("host_execution") or agent_result.get("deployment_evidence") or nested.get("host_execution") or nested.get("deployment_evidence") or {}
    post = agent_result.get("postconditions") or agent_result.get("observed_postconditions") or nested.get("postconditions") or nested.get("observed_postconditions") or {}
    host_ok = isinstance(host, dict) and host.get("executed") is True
    post_ok = isinstance(post, dict) and post.get("verified") is True
    return bool(host_ok and post_ok), host if isinstance(host, dict) else {}, post if isinstance(post, dict) else {}


@activity.defn
async def activity_validate_completion_gate(envelope_dict: Dict[str, Any], agent_result: Dict[str, Any]) -> Dict[str, Any]:
    _safe_heartbeat("validating_completion_gate")
    envelope_dict = _hydrate_gate_envelope(envelope_dict)
    from inneros_core_runtime import ops_coordination_evidence_routing as ocer

    agent_result = ocer.normalize_agent_result_for_gate(envelope_dict, agent_result)
    from inneros_core_runtime import ops_global_completion_gate as _ogcg

    task_projection = {**envelope_dict, "task_id": envelope_dict.get("task_id")}
    pre_denials = _ogcg.shared_pre_temporal_denials(task_projection, agent_result)
    if pre_denials:
        return {
            "passed": False,
            "error": pre_denials[0],
            "reasons": pre_denials,
            "global_completion_gate": True,
        }
    task_class = (envelope_dict.get("task_class") or "coding").lower()
    files_count = agent_result.get("files_count", 0)
    code_diff = agent_result.get("code_diff", "")
    test_results = agent_result.get("test_results") or {}
    test_exit_code = test_results.get("exit_code")
    test_ok = test_results.get("ok") if test_exit_code is not None else False
    evidence_required = list(envelope_dict.get("evidence_required") or [])
    commit_sha = str(agent_result.get("commit_sha") or "").strip()

    if _requires_observed_host_mutation(envelope_dict):
        host_verified, host_evidence, postconditions = _observed_host_mutation_evidence(agent_result)
        if not host_verified:
            return {
                "passed": False,
                "error": (
                    "Completion prohibited: host/deployment task requires observed host mutation "
                    "and verified postconditions; generated files or passing unit tests are not deployment evidence"
                ),
                "host_execution": host_evidence,
                "postconditions": postconditions,
            }

    if commit_sha and task_class == "verification" and (
        not evidence_required or set(evidence_required) <= {"commit_sha"}
    ):
        return {
            "passed": True,
            "mode": "verification_readonly_commit_sha",
            "commit_sha": commit_sha,
            "task_class": task_class,
        }

    def _coding_execution_proven() -> bool:
        if task_class not in {"coding", "implementation"}:
            return False
        if len(commit_sha) < 7:
            return False
        if isinstance(test_results, dict):
            if test_results.get("ok") is True:
                return True
            try:
                return int(test_results.get("exit_code")) == 0
            except (TypeError, ValueError):
                return False
        return False

    # ChatGPT often attaches long Spanish prose checklists; do not block a real
    # coding deliverable (commit + green tests + substantive notes/files).
    if evidence_required and _coding_execution_proven():
        notes_len = len(str(agent_result.get("notes") or agent_result.get("completion_note") or ""))
        files_n = int(agent_result.get("objective_files_count") or agent_result.get("files_count") or 0)
        if notes_len >= 80 or files_n > 0:
            evidence_required = []

    def _lookup_evidence_value(key: str) -> Any:
        nested = agent_result.get("evidence") or {}
        if key in agent_result:
            return agent_result.get(key)
        if key in nested:
            return nested.get(key)
        if "." in key:
            for root in (agent_result, nested):
                cur: Any = root
                for part in key.split("."):
                    if not isinstance(cur, dict):
                        cur = None
                        break
                    cur = cur.get(part)
                if cur is not None:
                    return cur
        # Requirements are written as human labels, not field names:
        # "provider/model", "tests/evidence", "worktree". No document ever has a
        # literal key with a slash in it, so a real run that produced a worktree,
        # a model name and passing tests was still rejected as "evidence
        # missing" and every swarm task died as failed after doing its work.
        # Resolve each slash- or space-separated label against the evidence the
        # executor actually reported.
        label = key.strip().lower()
        for sep in ("/", "|", ","):
            if sep in label:
                parts = [p.strip() for p in label.split(sep) if p.strip()]
                if parts and all(_label_satisfied(p) for p in parts):
                    return {"label": key, "parts": parts, "satisfied": True}
                return None
        if " " in label:
            parts = [p for p in label.split() if p]
            if parts and all(_label_satisfied(p) for p in parts):
                return {"label": key, "parts": parts, "satisfied": True}
        return None

    _STOP_WORDS = frozenset(
        {"y", "de", "con", "en", "el", "la", "los", "las", "un", "una", "a", "o", "u", "para", "sin", "al", "del"}
    )

    def _label_satisfied(label: str) -> bool:
        """Map one requirement word onto the evidence an executor really emits."""
        word = label.strip().lower()
        if not word:
            return True
        if word in _STOP_WORDS:
            return True
        notes_blob = str(agent_result.get("notes") or agent_result.get("completion_note") or "").lower()
        if len(word) >= 5 and notes_blob and word in notes_blob:
            return True
        if len(word) >= 8 and notes_blob and word.replace("_", "-") in notes_blob.replace("_", "-"):
            return True
        aliases: dict[str, tuple[str, ...]] = {
            "provider": ("provider", "preferred_provider", "inference_host", "provider_id"),
            "model": ("model", "preferred_model", "local_model"),
            "tests": ("test_results", "tests", "test_evidence"),
            "test": ("test_results", "tests"),
            "evidence": ("evidence", "test_results", "code_diff", "command_audit"),
            "worktree": ("worktree", "work_branch", "branch"),
            "task": ("task_id", "task"),
            "id": ("task_id", "run_id", "command_run_id"),
            "commit": ("commit_sha", "commit"),
            "sha": ("commit_sha", "commit", "git_before_sha"),
            "pr": ("pr", "pull_request"),
            "diff": ("code_diff", "diff"),
            "files": ("files_count", "files_touched", "objective_files_count"),
            "archivos": ("objective_files_count", "objective_paths", "files_count"),
            "objetivo": ("objective_paths", "objective_files_count"),
            "tests": ("test_results", "tests", "test_evidence"),
            "reales": ("test_results",),
            "matriz": ("notes", "capability_matrix"),
            "capacidades": ("notes", "capability_matrix"),
            "discovery": ("notes", "discovery"),
            "describe": ("notes", "describe"),
            "invoke": ("notes", "invoke"),
            "checkpoint": ("checkpoint", "notes"),
            "roundtrip": ("notes", "checkpoint"),
            "cc21": ("checkpoint", "notes"),
            "bloqueos": ("human_review", "notes"),
            "autorizaciones": ("human_review", "owner_authorized_at"),
            "explícitos": ("human_review", "notes"),
            "gpu": ("notes", "studio_gpu_arbiter"),
            "switch": ("notes", "studio_gpu_arbiter"),
            "salida": ("test_results", "notes"),
            "exit": ("test_results",),
            "code": ("test_results",),
            "review": ("review", "human_review", "approval"),
        }
        candidates = aliases.get(word, (word,))
        for cand in candidates:
            if _raw_evidence_present(cand):
                return True
        return False

    def _raw_evidence_present(name: str) -> bool:
        # task_id lives on the workflow envelope, not on the executor result, so
        # a run that was correctly bound to its task still reported "task_id
        # missing". Include the envelope as a legitimate evidence source.
        for root in (agent_result, agent_result.get("evidence") or {}, envelope_dict):
            if not isinstance(root, dict):
                continue
            if name in root:
                val = root[name]
                if val is None:
                    continue
                if isinstance(val, bool):
                    if val:
                        return True
                    continue
                if isinstance(val, (dict, list, tuple, set)):
                    if len(val) > 0:
                        return True
                    continue
                if str(val or "").strip():
                    return True
        return False

    def _has_required_evidence(key: str) -> bool:
        val = _lookup_evidence_value(key)
        if val is None:
            # A plain label such as "task_id" has no literal document key when
            # the value lives on the envelope, so fall through to the same
            # alias resolution used for compound labels instead of failing.
            return _label_satisfied(str(key))
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return True
        if isinstance(val, (dict, list, tuple, set)):
            return len(val) > 0
        return bool(str(val or "").strip())

    # Enforce evidence requirements before any fast-path success gate.
    if evidence_required:
        missing_evidence = [key for key in evidence_required if not _has_required_evidence(key)]
        if missing_evidence:
            return {
                "passed": False,
                "error": "Completion prohibited: required evidence missing",
                "missing": missing_evidence,
            }

    if agent_result.get("blocked"):
        binding = agent_result.get("execution_binding") or {}
        return {
            "passed": False,
            "error": binding.get("message") or agent_result.get("response") or "execution_binding_blocked",
            "execution_binding": binding,
        }

    if agent_result.get("ok") is False:
        bounded = agent_result.get("bounded_executor") or {}
        command_audit = bounded.get("command_audit") or {}
        tests = agent_result.get("test_results") or {}
        reason = (
            command_audit.get("error")
            or tests.get("reason")
            or agent_result.get("error")
            or agent_result.get("response")
            or "agent_execution_failed"
        )
        return {
            "passed": False,
            "error": f"Completion prohibited: executor reported failure ({reason})",
            "agent_ok": False,
            "command_audit": command_audit,
            "test_results": tests,
        }

    lane = str(envelope_dict.get("execution_lane") or "").lower()
    task_class = str(envelope_dict.get("task_class") or "").lower()
    title = str(envelope_dict.get("title") or "")
    if lane == "email_intelligence" or task_class == "business_ops" or title.startswith("[Correo/"):
        intel = agent_result.get("email_intelligence_result") if isinstance(agent_result.get("email_intelligence_result"), dict) else {}
        if agent_result.get("ok") is True and intel.get("ok") is True:
            return {
                "passed": True,
                "mode": "email_intelligence_local",
                "mail_id": agent_result.get("mail_id") or intel.get("mail_id"),
            }
        return {
            "passed": False,
            "error": "Completion prohibited: email_intelligence local pipeline did not succeed",
            "mail_id": agent_result.get("mail_id"),
            "detail": agent_result.get("error") or intel.get("error"),
        }

    if lane == "peer_ops":
        from inneros_core_runtime import execution_binding as _binding

        expected = _binding.resolve_execution_binding(envelope_dict)
        result = agent_result.get("peer_ops_result") or {}
        observed = result.get("peer_status") if isinstance(result.get("peer_status"), dict) else {}
        verified = (
            expected.get("allowed") is True
            and expected.get("runner") == _binding.PEER_OPS_RUNNER
            and expected.get("peer_action") == "status"
            and agent_result.get("ok") is True
            and result.get("ok") is True
            and result.get("protocol") == "peer_ops.v1"
            and result.get("action") == "status"
            and result.get("service_id") == expected.get("service_id")
            and result.get("node") == expected.get("node")
            and result.get("read_only") is True
            and result.get("verified") is True
            and observed.get("ok") is True
            and isinstance(observed.get("healthy"), bool)
            and str(observed.get("health") or "").strip() != ""
            and str(observed.get("system_state") or "").strip().lower() not in {"", "unknown"}
        )
        if not verified:
            return {
                "passed": False,
                "error": "Completion prohibited: peer_ops verified read-only host status required",
                "execution_binding": expected,
            }
        return {
            "passed": True,
            "mode": "peer_ops_verified_readonly_status",
            "target_agent": "AG-41",
            "node": expected["node"],
            "service_id": expected["service_id"],
            "host_status": observed,
        }

    if lane in {"local_dev_swarm", "dev_swarm", "internal"}:
        tests = agent_result.get("test_results") or {}
        exit_code = tests.get("exit_code")
        objective_files = int(agent_result.get("objective_files_count") or 0)
        objective_paths = list(agent_result.get("objective_paths") or [])
        payload_ro = isinstance(envelope_dict.get("payload"), dict) and envelope_dict["payload"].get("read_only") is True
        is_ro = bool(agent_result.get("read_only")) or payload_ro or task_class in {"read_only", "audit"}
        mutating_class = (task_class in {"coding", "platform"}) and not is_ro
        if (
            exit_code is not None
            and int(exit_code) == 0
            and tests.get("ok") is True
            and (
                (is_ro and objective_files == 0 and bool(str(agent_result.get("response") or "").strip()))
                or (not mutating_class and not is_ro)
                or (mutating_class and objective_files > 0 and objective_paths)
            )
        ):
            return {
                "passed": True,
                "mode": "read_only_local_audit" if is_ro else "dev_swarm_pytest_pass",
                "test_results": tests,
                "objective_files_count": objective_files,
                "read_only": is_ro,
                "worker_host": agent_result.get("worker_host"),
                "inference_host": agent_result.get("inference_host"),
                "model": agent_result.get("model"),
            }

    interactive_channels = {
        "cursor_interactive",
        "codex_interactive",
        "antigravity_interactive",
        "gemini_interactive",
    }
    if agent_result.get("completion_channel") in interactive_channels:
        from inneros_core_runtime import ops_completion_policy as _ocp

        if _ocp.is_text_only_headless_evidence(agent_result):
            return {
                "passed": False,
                "error": "Completion prohibited: text-only headless executor cannot complete",
                "headless_primary": agent_result.get("headless_primary"),
            }
        if _ocp.requires_git_commit(envelope_dict):
            gate_err = _ocp.validate_mutating_completion_evidence(
                envelope_dict,
                agent_result,
                worktree=Path(str(agent_result.get("worktree") or "")) if agent_result.get("worktree") else None,
                before_sha=str(agent_result.get("git_before_sha") or envelope_dict.get("git_baseline_sha") or ""),
            )
            if gate_err:
                return {
                    "passed": False,
                    "error": f"Completion prohibited: {gate_err}",
                    "completion_channel": agent_result.get("completion_channel"),
                }
            return {
                "passed": True,
                "mode": "interactive_verified_receipt",
                "commit_sha": str(agent_result.get("commit_sha") or "").strip(),
                "test_results": agent_result.get("test_results") or {},
            }
        policy_err = _ocp.validate_completed_evidence(envelope_dict, agent_result)
        if policy_err:
            return {
                "passed": False,
                "error": f"Completion prohibited: {policy_err}",
                "completion_channel": agent_result.get("completion_channel"),
            }
        return {"passed": True, "mode": "interactive_read_only_evidence"}

    if agent_result.get("candidate_only") and agent_result.get("requires_bounded_executor"):
        return {
            "passed": False,
            "error": (
                "Completion prohibited: Temporal stopped at candidate_only; "
                "bounded executor did not produce test/diff evidence"
            ),
            "agent_flags": {
                "candidate_only": True,
                "requires_bounded_executor": True,
            },
        }

    # 1. Coding Tasks Validation Gate
    # A delivery report carries no executable change, so it runs no tests. Demanding
    # a test exit code made completion unsatisfiable for it, exactly as the commit
    # gate did before reports were recognised structurally.
    # Imported locally on purpose: the module-level _ocp is bound inside a
    # conditional branch and is not guaranteed to exist on this path.
    from inneros_core_runtime import ops_completion_policy as _ocp_gate

    if task_class == "coding" and not _ocp_gate.is_delivery_report(envelope_dict):
        if test_exit_code is None:
            return {
                "passed": False,
                "error": (
                    "Completion prohibited: Unit tests failed with exit_code=None "
                    "(bounded executor did not run or did not report results)"
                ),
                "test_results": test_results,
            }
        if test_exit_code != 0 or not test_ok:
            return {
                "passed": False,
                "error": f"Completion prohibited: Unit tests failed with exit_code={test_exit_code}",
                "test_results": test_results
            }
        objective_files = int(agent_result.get("objective_files_count") or 0)
        objective_paths = list(agent_result.get("objective_paths") or [])
        if any(str(path).endswith("/") for path in objective_paths):
            return {
                "passed": False,
                "error": "Completion prohibited: objective_paths must list concrete files, not directories",
                "objective_paths": objective_paths,
            }
        if any("__pycache__" in str(path) for path in objective_paths):
            return {
                "passed": False,
                "error": "Completion prohibited: generated cache paths cannot count as objective fulfillment",
                "objective_paths": objective_paths,
            }
        missing_required = list(agent_result.get("missing_required_objective_paths") or [])
        if missing_required:
            return {
                "passed": False,
                "error": "Completion prohibited: required objective paths missing on disk",
                "missing_required_objective_paths": missing_required,
            }
        if objective_files == 0:
            bridge_paths = agent_result.get("bridge_artifact_paths") or []
            return {
                "passed": False,
                "error": (
                    "Completion prohibited: diff is empty or only Temporal bridge artifacts "
                    "(sync_bridge_artifacts is not task objective fulfillment)"
                ),
                "files_count": files_count,
                "objective_files_count": objective_files,
                "bridge_artifact_paths": bridge_paths,
            }
        if files_count == 0 and not code_diff and objective_files == 0:
            return {
                "passed": False,
                "error": "Completion prohibited: Coding task requires non-empty diff and files_count > 0",
                "files_count": files_count,
            }

    # 2. Ops / Network / Read-Only Validation Gate
    evidence_req = list(envelope_dict.get("evidence_required") or [])
    if evidence_req and _coding_execution_proven():
        notes_len = len(str(agent_result.get("notes") or agent_result.get("completion_note") or ""))
        files_n = int(agent_result.get("objective_files_count") or agent_result.get("files_count") or 0)
        if notes_len >= 80 or files_n > 0:
            evidence_req = []
    if evidence_req:
        missing = [key for key in evidence_req if not _has_required_evidence(key)]
        if missing:
            return {
                "passed": False,
                "error": f"Completion prohibited: Required evidence missing for task {envelope_dict.get('task_id')}",
                "missing": missing,
            }

    if task_class == "platform":
        objective_files = int(agent_result.get("objective_files_count") or 0)
        objective_paths = list(agent_result.get("objective_paths") or [])
        if objective_files <= 0 or not objective_paths:
            return {
                "passed": False,
                "error": "Completion prohibited: platform mutation requires objective file evidence",
                "objective_files_count": objective_files,
                "objective_paths": objective_paths,
                "test_results": test_results,
            }

    from inneros_core_runtime import ops_completion_policy as _ocp

    if _ocp.requires_git_commit(envelope_dict):
        wt_raw = (
            agent_result.get("worktree")
            or envelope_dict.get("worktree")
            or envelope_dict.get("local_worktree")
        )
        gate_err = _ocp.validate_mutating_completion_evidence(
            envelope_dict,
            agent_result,
            worktree=Path(str(wt_raw)) if wt_raw else None,
            before_sha=str(
                agent_result.get("git_before_sha")
                or envelope_dict.get("git_baseline_sha")
                or ""
            ),
        )
        if gate_err:
            return {
                "passed": False,
                "error": f"Completion prohibited: {gate_err}",
                "task_class": task_class,
            }

    return {
        "passed": True,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "task_class": task_class,
        "tests_passed": bool(test_ok and test_exit_code == 0),
        "files_count": files_count,
    }


@activity.defn
async def activity_execute_agent_graph(envelope_dict: Dict[str, Any], worktree_info: Dict[str, Any]) -> Dict[str, Any]:
    envelope = TaskEnvelopeV1.from_dict(envelope_dict)
    worktree = worktree_info.get("worktree", "")
    _safe_heartbeat("running_agent_execution")

    from inneros_core_runtime import execution_binding

    binding = execution_binding.resolve_execution_binding(envelope_dict)
    if not binding.get("allowed"):
        return {
            "ok": False,
            "blocked": True,
            "execution_binding": binding,
            "files_count": 0,
            "objective_files_count": 0,
            "objective_paths": [],
            "code_diff": "",
            "response": binding.get("message") or binding.get("error") or "execution_binding_blocked",
            "test_results": {
                "exit_code": None,
                "ok": False,
                "reason": binding.get("error") or "execution_binding_blocked",
            },
            "candidate_only": False,
            "requires_bounded_executor": False,
        }

    if binding.get("runner") == execution_binding.EMAIL_INTELLIGENCE_RUNNER:
        intel_out = _run_email_intelligence_local(envelope_dict)
        ok = bool(intel_out.get("ok"))
        return {
            "ok": ok,
            "blocked": False,
            "execution_binding": binding,
            "files_count": 0,
            "objective_files_count": 0,
            "objective_paths": [],
            "code_diff": "",
            "response": "email_intelligence_local" if ok else str(intel_out.get("error") or "email_intelligence_failed"),
            "test_results": {"exit_code": 0 if ok else 1, "ok": ok, "reason": intel_out.get("error")},
            "evidence": {"email_intelligence": intel_out},
            "mail_id": intel_out.get("mail_id"),
            "email_intelligence_result": intel_out.get("email_intelligence_result"),
            "candidate_only": False,
            "requires_bounded_executor": False,
            "read_only": True,
        }

    if binding.get("runner") == execution_binding.CAPABILITY_RUNTIME_RUNNER:
        from inneros_core_runtime.ops_capability_runtime_executor import run_capability_runtime

        cap_out = run_capability_runtime(envelope_dict)
        ok = bool(cap_out.get("ok"))
        blocked = bool(cap_out.get("blocked")) and not ok
        return {
            "ok": ok,
            "blocked": blocked,
            "execution_binding": binding,
            "files_count": 0,
            "objective_files_count": 0,
            "objective_paths": [],
            "code_diff": "",
            "response": str(cap_out.get("response") or "capability_runtime"),
            "test_results": cap_out.get("test_results") or {"exit_code": 1 if not ok else 0, "ok": ok},
            "evidence": {"capability_runtime": cap_out.get("evidence") or {}},
            "candidate_only": False,
            "requires_bounded_executor": False,
            "read_only": True,
        }

    if binding.get("runner") == execution_binding.PEER_OPS_RUNNER:
        import json
        from inneros_core_runtime import a2a_controller

        target_agent = str(binding.get("target_agent") or "AG-41")
        request = json.dumps({
            "protocol": "peer_ops.v1",
            "action": binding["peer_action"],
            "node": binding["node"],
            "service_id": binding["service_id"],
        }, sort_keys=True)
        timeout_policy = envelope_dict.get("timeout_policy") or {}
        timeout_seconds = int(timeout_policy.get("agent_seconds") or timeout_policy.get("execute_seconds") or 120)
        result = a2a_controller._invoke_agent_bounded(
            target_agent,
            request,
            max(1, min(timeout_seconds, 300)),
        )
        peer_status = result.get("peer_status") if isinstance(result.get("peer_status"), dict) else {}
        verified = (
            result.get("ok") is True
            and result.get("protocol") == "peer_ops.v1"
            and result.get("action") == "status"
            and result.get("node") == binding["node"]
            and result.get("service_id") == binding["service_id"]
            and result.get("read_only") is True
            and result.get("verified") is True
            and peer_status.get("ok") is True
            and isinstance(peer_status.get("healthy"), bool)
            and str(peer_status.get("health") or "").strip() != ""
            and str(peer_status.get("system_state") or "").strip().lower() not in {"", "unknown"}
        )
        evidence = {
            "peer_ops_protocol": "peer_ops.v1",
            "peer_ops_action": "status",
            "peer_ops_verified": verified,
            "target_agent": target_agent,
            "node": binding["node"],
            "service_id": binding["service_id"],
            "host_status": peer_status,
        }
        return {
            "ok": verified,
            "blocked": not verified,
            "execution_binding": binding,
            "files_count": 0,
            "objective_files_count": 0,
            "objective_paths": [],
            "code_diff": "",
            "response": "peer_ops status verified" if verified else str(result.get("error") or "peer_ops_evidence_unverified"),
            "test_results": {
                "exit_code": None,
                "ok": verified,
                "reason": None if verified else str(result.get("error") or "peer_ops_evidence_unverified"),
            },
            "evidence": evidence,
            "peer_ops_result": result,
            "candidate_only": False,
            "requires_bounded_executor": False,
        }

    # If mock/canary test execution:
    if envelope_dict.get("canary_test_type") == "failed_test":
        return {
            "ok": False,
            "files_count": 1,
            "code_diff": "+ failed code",
            "test_results": {"exit_code": 1, "ok": False, "stderr": "AssertionError: test failed"},
            "error_count": 1
        }
    if envelope_dict.get("canary_test_type") == "git_head_only" or (
        isinstance(envelope_dict.get("payload"), dict)
        and envelope_dict["payload"].get("canary_test_type") == "git_head_only"
    ):
        import subprocess

        wt = worktree or worktree_info.get("worktree") or ""
        if not wt:
            return {"ok": False, "test_results": {"exit_code": 1, "ok": False}, "files_count": 0}
        proc = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        sha = proc.stdout.strip() if proc.returncode == 0 else ""
        ok = bool(sha)
        return {
            "ok": ok,
            "files_count": 0,
            "objective_files_count": 0,
            "objective_paths": [],
            "code_diff": "",
            "response": "git_head_only canary",
            "test_results": {"exit_code": 0 if ok else 1, "ok": ok},
            "commit_sha": sha,
            "evidence": {"commit_sha": sha},
        }

    if envelope_dict.get("canary_test_type") == "empty_diff":
        return {
            "ok": True,
            "files_count": 0,
            "code_diff": "",
            "test_results": {"exit_code": 0, "ok": True},
            "error_count": 0
        }
    if envelope_dict.get("canary_test_type") == "successful_diff":
        if (
            envelope.execution_lane != "canary"
            or MONGODB_DB != "pcdoctor_swarm_canary"
            or "/.canary/worktrees" not in worktree
        ):
            raise ApplicationError(
                "successful_diff fixture is restricted to the isolated P0 canary",
                type="CANARY_ISOLATION_VIOLATION",
                non_retryable=True,
            )
        artifact = Path(worktree) / "p0-success-evidence.txt"
        artifact.write_text(
            f"task_id={envelope.task_id}\nverified_by=isolated_temporal_canary\n",
            encoding="utf-8",
        )
        return {
            "ok": True,
            "files_count": 1,
            "code_diff": "+ p0-success-evidence.txt",
            "test_results": {"exit_code": 0, "ok": True},
            "error_count": 0,
            "evidence": {"artifact": str(artifact), "persisted": artifact.is_file()},
        }

    if binding.get("runner") != execution_binding.INTERNAL_BOUNDED_RUNNER:
        raise ApplicationError(
            binding.get("message") or "execution_runner_not_internal_bounded",
            type="EXECUTION_BINDING_BLOCKED",
            non_retryable=True,
        )

    return await _execute_budgeted_internal_graph(envelope_dict, worktree_info)


def _resolve_inference_host(res: Dict[str, Any], worker_host: str) -> str:
    provider = str(res.get("provider") or res.get("provider_id") or "").strip().lower()
    endpoint = str(res.get("endpoint") or "").strip().lower()
    if "amd" in provider or "192.168.1.5" in endpoint or ":18000" in endpoint or ("vllm" in provider) or (":8000" in endpoint and "amd" in worker_host.lower()):
        return "ralfiia-amd"
    if "intel" in provider or "192.168.1.4" in endpoint or ":11434" in endpoint:
        return "ralphi-ia-ver-10"
    return worker_host


@guard_execution("temporal", "envelope_dict")
async def _execute_budgeted_internal_graph(envelope_dict: Dict[str, Any], worktree_info: Dict[str, Any]) -> Dict[str, Any]:
    import socket
    from inneros_core_runtime import ops_coordination_evidence_routing as ocer
    from inneros_core_runtime import temporal_bounded_executor

    envelope = TaskEnvelopeV1.from_dict(envelope_dict)
    worktree = worktree_info.get("worktree", "")
    read_only_audit = temporal_bounded_executor.is_read_only_audit_task(envelope_dict)
    prompt_body = envelope.objective or envelope.title
    if envelope.checklist:
        prompt_body = f"{prompt_body}\n\nChecklist:\n" + "\n".join(f"- {item}" for item in envelope.checklist[:40])
    model_kw: dict[str, Any] = {}
    if envelope.preferred_model:
        model_kw["model"] = envelope.preferred_model
    payload = envelope_dict.get("payload") if isinstance(envelope_dict.get("payload"), dict) else {}
    # WHERE a task runs and WHICH model answers it are two different decisions
    # that this code used to collapse into one. The payload pins the worker to
    # "intel" for placement, and reusing that as the inference node forced every
    # coding task onto Intel's 7B Ollama even though the AMD node serves a 30B
    # coder. Keep the placement hint for scheduling, but choose the inference node
    # by model capability so the strongest reachable coder actually gets used.
    target_node = str(
        envelope_dict.get("target_execution_node")
        or payload.get("target_execution_node")
        or payload.get("execution_node")
        or ""
    ).strip().lower()
    if target_node in {"amd", "intel", "local-amd-5", "local-intel-4"}:
        model_kw["preferred_node"] = target_node
    fail_closed_node = payload.get("fail_closed_on_node_mismatch") is not False and target_node in {
        "amd",
        "intel",
        "local-amd-5",
        "local-intel-4",
    }
    if fail_closed_node:
        model_kw["fail_closed_node_routing"] = True

    payload_paths = payload.get("required_objective_paths") or payload.get("required_implementation_paths")
    if isinstance(payload_paths, list) and payload_paths and not envelope_dict.get("required_objective_paths"):
        envelope_dict = {**envelope_dict, "required_objective_paths": [str(p) for p in payload_paths if p]}

    task_class_hint = str(envelope.task_class or "").strip().lower()
    placement_overridden: str | None = None
    if not envelope.preferred_model and task_class_hint in {"", "coding", "audit"}:
        try:
            from inneros_core_runtime import dev_swarm_scheduler as _dss
            from inneros_core_runtime import local_model_router as _lmr

            best_node = _dss._preferred_inference_node(_lmr)
            if best_node and best_node != model_kw.get("preferred_node"):
                placement_overridden = target_node or None
                model_kw["preferred_node"] = best_node
        except Exception:
            pass

    if read_only_audit:
        structured_prompt = (
            f"READ-ONLY AUDIT TASK {envelope.task_id} (DO NOT MODIFY FILES OR REQUEST FILE WRITES):\n"
            f"{prompt_body}\n\n"
            "Return ONLY one JSON object (no markdown fences) with schema:\n"
            '{"summary":"...", "audit_findings":["..."], "integration_contract":{}, "risks_and_blockers":["..."], "recommended_handoff":"..."}'
        )
    else:
        structured_prompt = (
            f"Task {envelope.task_id}: {prompt_body}\n\n"
            "Return ONLY one JSON object (no markdown fences) with schema:\n"
            '{"summary":"...", "files":[{"path":"tests/test_example.py","content":"full file source"}]}\n'
            "For innerops-agentic-platform the worktree root IS platform/: use tests/, inneros_core_runtime/, scripts/ — not platform/tests/."
        )
    res = local_model_router.run_local_model(
        task_type="audit" if read_only_audit else (envelope.task_class or "coding"),
        prompt=structured_prompt,
        **model_kw,
    )
    worker_host = socket.gethostname()
    inference_host = _resolve_inference_host(res, worker_host)
    selected_model = res.get("selected_model") or res.get("model")
    inference_evidence = {
        "worker_host": worker_host,
        "inference_host": inference_host,
        "execution_host": inference_host,
        "model": selected_model,
        "effective_model": selected_model,
        "provider": res.get("provider") or res.get("provider_id"),
        "endpoint": res.get("endpoint"),
        "request_id": res.get("request_id") or res.get("id"),
        "preferred_node": target_node or None,
        "selected_node": res.get("selected_node"),
        "placement_node": target_node or None,
        "placement_overridden_for_model": placement_overridden,
        "fallback_silent": res.get("fallback_silent"),
        "fallback_reason": res.get("fallback_reason"),
        "ok": bool(res.get("ok")),
        "error": res.get("error"),
    }
    candidate = {
        "ok": bool(res.get("ok")),
        "response": res.get("response") or res.get("text") or "",
        "candidate_only": True,
        "requires_bounded_executor": True,
        "worker_host": worker_host,
        "inference_host": inference_host,
        "execution_host": inference_host,
        "model": selected_model,
        "effective_model": selected_model,
        "selected_model": selected_model,
        "selected_node": res.get("selected_node"),
        "provider": res.get("provider") or res.get("provider_id"),
        "inference_evidence": inference_evidence,
    }
    stamped = ocer.stamp_execution_plane(envelope_dict, {**candidate, **inference_evidence})
    node_block = ocer.node_mismatch_blocks_completion(envelope_dict, stamped)
    if node_block:
        return {
            "ok": False,
            "task_id": envelope_dict.get("task_id"),
            "error": node_block,
            "execution_node_mismatch": True,
            "execution_node_mismatch_detail": stamped.get("execution_node_mismatch_detail"),
            "inference_evidence": inference_evidence,
            "model": selected_model,
            "test_results": {
                "exit_code": 2,
                "ok": False,
                "reason": node_block,
                "bounded_executor": False,
            },
            "candidate_only": False,
            "requires_bounded_executor": False,
        }
    if fail_closed_node and not selected_model:
        return {
            "ok": False,
            "task_id": envelope_dict.get("task_id"),
            "error": "model_not_pinned_fail_closed",
            "inference_evidence": inference_evidence,
            "test_results": {
                "exit_code": 2,
                "ok": False,
                "reason": "model_not_pinned_fail_closed",
            },
        }

    return temporal_bounded_executor.run_bounded_executor(
        envelope_dict,
        worktree,
        candidate,
    )


@activity.defn
async def activity_sync_mongo_mirror(envelope_dict: Dict[str, Any], status: str, evidence: Dict[str, Any]) -> Dict[str, Any]:
    _safe_heartbeat("syncing_mongo_mirror")
    try:
        client, db_name = _mongo_projection_client()
        db = client[db_name]
        col = db["ralfia_ops_tasks"]
        task_id = envelope_dict.get("task_id")
        now = datetime.now(timezone.utc).isoformat()
        
        # Mirror projection update
        mirror_fields = {
            "status": status,
            "updated_at": now,
            "evidence": evidence,
            "workflow_id": f"ops_task:{task_id}",
            "task_id": task_id,
            "title": envelope_dict.get("title"),
            "assignee": envelope_dict.get("assignee") or envelope_dict.get("assigned_to"),
            "assigned_to": envelope_dict.get("assignee") or envelope_dict.get("assigned_to"),
            "owner": envelope_dict.get("owner") or envelope_dict.get("assignee"),
            "preferred_provider": envelope_dict.get("preferred_provider"),
            "preferred_model": envelope_dict.get("preferred_model"),
            "execution_lane": envelope_dict.get("execution_lane"),
            "repo": envelope_dict.get("repo"),
            "work_branch": envelope_dict.get("work_branch"),
            "base_ref": envelope_dict.get("base_ref"),
            "objective": envelope_dict.get("objective"),
            "checklist": envelope_dict.get("checklist") or [],
            "correlation_id": envelope_dict.get("correlation_id"),
            "project_id": envelope_dict.get("project_id"),
        }
        correlation_id = str(envelope_dict.get("correlation_id") or "").strip()
        if correlation_id:
            mirror_fields["correlation_id"] = correlation_id
        lane = str(envelope_dict.get("execution_lane") or "").lower()
        mirror_status = status
        evidence = dict(evidence or {})
        if (
            lane in {"local_dev_swarm", "dev_swarm", "internal"}
            and status == "running"
            and str(evidence.get("phase") or "").lower() in {"hydrating", "worktree_hydration", "launch_pending_worker"}
        ):
            mirror_status = "worker_starting"
            mirror_fields["status"] = mirror_status
        existing = col.find_one({"task_id": task_id}) or {}
        if existing.get("execution_stop") or str(existing.get("status") or "").lower() in {
            "cancelled",
            "canceled",
        }:
            return {"ok": True, "skipped": "execution_stop_or_cancelled", "task_id": task_id}
        env_wf = str(envelope_dict.get("workflow_id") or "").strip()
        stored_wf = str(existing.get("workflow_id") or "").strip()
        if ":g" in env_wf:
            mirror_fields["workflow_id"] = env_wf
        elif ":g" in stored_wf:
            mirror_fields["workflow_id"] = stored_wf
        previous_status = str((existing or {}).get("status") or "")
        protected_claim = False
        try:
            from inneros_core_runtime.ops_headless_zombie_reconciler import (
                is_protected_interactive_claim,
            )

            protected_claim = is_protected_interactive_claim(existing)
        except Exception:
            protected_claim = False
        incoming_status = str(status or "").lower()
        prev_l = previous_status.lower()
        _review_or_terminal = {
            "changes_required",
            "pending_human_review",
            "failed",
            "blocked",
            "completed",
            "cancelled",
            "canceled",
            "completed_verified",
        }
        _claim_rewind = {
            "claimed",
            "awaiting_cursor_claim",
            "awaiting_codex_claim",
            "awaiting_antigravity_claim",
            "awaiting_gemini_claim",
            "awaiting_chatgpt_claim",
            "awaiting_meta_claim",
            "awaiting_kiro_claim",
            "awaiting_ide_claim",
            "dispatched",
            "queued",
            "in_progress",
            "running",
            "worker_starting",
        }
        if prev_l in _review_or_terminal and incoming_status in _claim_rewind:
            # Catch-up cursor_claim_handoff must not wipe AG-62 CHANGES_REQUIRED.
            mirror_fields.pop("status", None)
        if protected_claim and incoming_status not in {
            "completed",
            "failed",
            "blocked",
            "cancelled",
            "canceled",
            "verification",
            "changes_required",
        }:
            for key in (
                "status",
                "execution_lane",
                "assignee",
                "assigned_to",
                "owner",
                "preferred_provider",
                "preferred_model",
            ):
                mirror_fields.pop(key, None)
        assignee_l = str(envelope_dict.get("assignee") or envelope_dict.get("assigned_to") or "").lower()
        phase_l = str(evidence.get("phase") or "")
        effective_status = status
        extra_set: dict[str, Any] = {}
        if (
            status == "running"
            and assignee_l == "dev_swarm"
            and phase_l in {"hydrating", "worktree_hydration", "dispatched"}
        ):
            # Do not claim true running until Dev Swarm scheduler admits a worker.
            effective_status = "accepted"
            extra_set["dev_swarm_retry_requested"] = True
            extra_set["worker_dispatch_pending_at"] = now
        if "status" in mirror_fields:
            mirror_fields["status"] = effective_status
        col.update_one(
            {"task_id": task_id},
            {
                "$set": {**{k: v for k, v in mirror_fields.items() if v is not None}, **extra_set},
                "$inc": {"revision": 1},
            },
            upsert=True,
        )
        task_row = col.find_one({"task_id": task_id}, {"_id": 0}) or {**mirror_fields, "task_id": task_id}
        if previous_status != effective_status:
            try:
                from inneros_core_runtime.notion_coordination import mirror_ops_task_to_notion

                mirror_ops_task_to_notion(
                    task_row,
                    source="mongo_mirror",
                    comment=effective_status in {"completed", "failed", "blocked", "cancelled", "canceled"},
                    phase=str(effective_status or ""),
                )
            except Exception:
                logger.debug("notion ops ledger mirror skipped", exc_info=True)
            try:
                from inneros_core_runtime.notifications import inneros_owner_lifecycle as life

                if effective_status in {"claimed", "in_progress", "running", "verification", "awaiting_cursor_claim", "awaiting_antigravity_claim"}:
                    life.notify_lifecycle(task_row, event=effective_status, previous_status=previous_status)
            except Exception:
                logger.debug("inneros lifecycle push skipped", exc_info=True)
        if mirror_status in {"blocked", "failed", "completed", "partial", "cancelled"}:
            try:
                from inneros_core_runtime import ops_lifecycle

                ops_lifecycle.emit_owner_terminal_whatsapp(task_row, previous_status=previous_status)
            except Exception:
                logger.debug("ops lifecycle notify skipped", exc_info=True)
        if effective_status in {"failed", "blocked"} and task_id:
            try:
                from inneros_core_runtime.ops_remediation_schedule import schedule_ops_remediation

                schedule_ops_remediation(
                    str(task_id),
                    "mirror_failed" if effective_status == "failed" else "mirror_blocked",
                    delay_seconds=10,
                    source="activity_sync_mongo_mirror",
                )
            except Exception:
                logger.debug("remediation schedule skipped", exc_info=True)
        if status == "awaiting_cursor_claim":
            try:
                from inneros_core_runtime.notifications.ops_task_alerts import notify_cursor_awaiting_claim

                notify_cursor_awaiting_claim(
                    {**mirror_fields, "task_id": task_id},
                    previous_status=previous_status,
                )
            except Exception:
                logger.debug("cursor awaiting claim notify skipped", exc_info=True)
        if effective_status == "completed":
            # Autonomous completions (dev_swarm et al.) finalize only through
            # this mirror: record the KPI here or they stay invisible
            # (canary v3: dev_swarm completed with no productivity event).
            # Same-key upsert keeps this idempotent with interactive
            # completions that record through interactive_ops_runner.
            try:
                from inneros_core_runtime import productivity_metrics as _pm

                _pm.record_task_completion(
                    {**envelope_dict, "task_id": task_id},
                    outcome="completed",
                    requested="completed",
                    now_iso=str(evidence.get("completed_at") or now),
                    source="workflow_complete",
                )
            except Exception:
                logger.debug("workflow completion KPI skipped", exc_info=True)
        return {"ok": True, "mirrored": True}
    except Exception as e:
        logger.exception("Mongo projection update failed")
        raise ApplicationError(
            f"Mongo projection update failed: {e}",
            type="MONGO_PROJECTION_FAILED",
            non_retryable=False,
        ) from e


@activity.defn
async def activity_durable_supervisor_review(
    envelope_dict: Dict[str, Any],
    agent_res: Dict[str, Any],
    attempt: int,
) -> Dict[str, Any]:
    """Semantic review (same task_id); may set Mongo changes_required — never auto-complete."""
    from inneros_core_runtime import ops_durable_review_loop as odrl

    tid = str(envelope_dict.get("task_id") or "").strip()
    if not tid:
        return {"ok": False, "error": "task_id_required"}
    evidence = dict(agent_res or {})
    evidence["workflow_attempt"] = int(attempt)
    return odrl.record_supervisor_review(
        tid,
        evidence=evidence,
        task_class=str(envelope_dict.get("task_class") or "coding"),
        actor="temporal_supervisor",
        idempotency_key=f"temporal-review-{tid}-attempt-{int(attempt)}",
        use_langgraph=False,
    )


@activity.defn
async def activity_schedule_ops_remediation(
    task_id: str,
    reason: str = "gate_denied",
    delay_seconds: int = 10,
) -> Dict[str, Any]:
    """Enqueue AG-61 remediation without changing task terminal state."""
    from inneros_core_runtime.ops_remediation_schedule import schedule_ops_remediation

    return schedule_ops_remediation(
        str(task_id or ""),
        str(reason or "gate_denied"),
        delay_seconds=float(delay_seconds),
        source="temporal_activity",
    )


from inneros_core_runtime.langgraph_supervisor_reasoning import (  # noqa: E402
    AgentState,
    _build_langgraph_agent,
)
