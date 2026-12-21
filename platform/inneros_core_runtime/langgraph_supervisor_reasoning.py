"""Semantic supervisor reasoning via LangGraph (optional dependency).

This module is the only supported LangGraph entrypoint for OPS coordination.
Execution lifecycle remains owned by Temporal; Mongo holds projections; this
graph performs read-only rubric reasoning (PASS vs CHANGES_REQUIRED) without
duplicating AG supervisor reports (76F4) or CreatorCore studio flows (FE48).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Literal, Optional, TypedDict

logger = logging.getLogger(__name__)

try:
    from langgraph.graph import END, START, StateGraph

    LANGGRAPH_AVAILABLE = True
except ImportError:
    LANGGRAPH_AVAILABLE = False
    StateGraph = None  # type: ignore[misc, assignment]
    START = END = None  # type: ignore[misc, assignment]

ALLOWED_CLOUD_GRANTS = frozenset({"gemini", "openai", "anthropic"})


class SupervisorState(TypedDict, total=False):
    task_id: str
    task_class: str
    objective: str
    evidence: Dict[str, Any]
    rubric: Dict[str, Any]
    phase: str
    verdict: str
    reasons: List[str]
    model_effective: str
    provider_effective: str
    inference_cost_usd: float
    trajectory_ok: bool
    error: Optional[str]


def _default_rubric(task_class: str) -> Dict[str, Any]:
    from inneros_core_runtime import ops_task_evals as ote

    return ote.rubric_for_task_class(task_class)


def build_semantic_supervisor_graph():
    """Compile LangGraph supervisor loop; None when langgraph is not installed."""
    if not LANGGRAPH_AVAILABLE or StateGraph is None:
        return None

    graph = StateGraph(SupervisorState)

    def ingest(state: SupervisorState) -> Dict[str, Any]:
        task_class = str(state.get("task_class") or "coding").lower()
        return {
            "phase": "score",
            "rubric": state.get("rubric") or _default_rubric(task_class),
        }

    def score(state: SupervisorState) -> Dict[str, Any]:
        from inneros_core_runtime import ops_task_evals as ote

        ev = dict(state.get("evidence") or {})
        rubric = dict(state.get("rubric") or {})
        scored = ote.score_evidence_against_rubric(
            task_id=str(state.get("task_id") or ""),
            task_class=str(state.get("task_class") or "coding"),
            evidence=ev,
            rubric=rubric,
        )
        return {
            "phase": "verdict",
            "reasons": scored.get("reasons") or [],
            "trajectory_ok": bool(scored.get("trajectory_ok")),
            "rubric": {**rubric, "scores": scored.get("scores")},
        }

    def verdict(state: SupervisorState) -> Dict[str, Any]:
        from inneros_core_runtime import ops_task_evals as ote

        reasons = list(state.get("reasons") or [])
        ev = dict(state.get("evidence") or {})
        deterministic = ote.deterministic_verdict(
            task_class=str(state.get("task_class") or "coding"),
            evidence=ev,
            reasons=reasons,
            trajectory_ok=bool(state.get("trajectory_ok")),
        )
        if deterministic.get("verdict"):
            return {
                "phase": "done",
                "verdict": deterministic["verdict"],
                "model_effective": "deterministic_rubric",
                "provider_effective": "inneros",
                "inference_cost_usd": 0.0,
            }

        grant = str(ev.get("cloud_model_grant") or "").strip().lower()
        if grant not in ALLOWED_CLOUD_GRANTS:
            return {
                "phase": "done",
                "verdict": "CHANGES_REQUIRED",
                "reasons": reasons + ["cloud_model_grant_required_for_ambiguous_verdict"],
                "model_effective": "qwen_local_default",
                "provider_effective": "inneros",
                "inference_cost_usd": 0.0,
            }

        from inneros_core_runtime import local_model_router

        prompt = (
            f"Supervisor review task {state.get('task_id')}. Return JSON only:\n"
            '{"verdict":"PASS"|"CHANGES_REQUIRED","reasons":["..."]}\n'
            f"Evidence:\n{json.dumps(ev, default=str)[:6000]}\n"
            f"Rubric scores:\n{json.dumps(state.get('rubric'), default=str)[:2000]}"
        )
        res = local_model_router.run_local_model(task_type="audit", prompt=prompt)
        raw = str(res.get("response") or res.get("text") or "")
        parsed: Dict[str, Any] = {}
        try:
            parsed = json.loads(raw.strip().strip("`").split("\n", 1)[-1])
        except Exception:
            parsed = {}
        v = str(parsed.get("verdict") or "CHANGES_REQUIRED").upper()
        if v not in {"PASS", "CHANGES_REQUIRED"}:
            v = "CHANGES_REQUIRED"
        return {
            "phase": "done",
            "verdict": v,
            "reasons": list(parsed.get("reasons") or reasons),
            "model_effective": str(res.get("model") or "unknown"),
            "provider_effective": str(res.get("provider") or res.get("provider_id") or grant),
            "inference_cost_usd": float(res.get("estimated_cost_usd") or 0.0),
        }

    graph.add_node("ingest", ingest)
    graph.add_node("score", score)
    graph.add_node("verdict", verdict)
    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "score")
    graph.add_edge("score", "verdict")
    graph.add_edge("verdict", END)
    return graph.compile()


def run_semantic_supervisor_review(
    *,
    task_id: str,
    task_class: str,
    evidence: Dict[str, Any],
    rubric: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Run supervisor graph or deterministic-only fallback."""
    from inneros_core_runtime import ops_task_evals as ote

    initial: SupervisorState = {
        "task_id": task_id,
        "task_class": task_class,
        "evidence": evidence,
        "rubric": rubric or {},
        "phase": "init",
        "reasons": [],
        "trajectory_ok": True,
    }
    compiled = build_semantic_supervisor_graph()
    if compiled is not None:
        try:
            out = compiled.invoke(initial)
            return {
                "ok": True,
                "backend": "langgraph_supervisor",
                "verdict": out.get("verdict"),
                "reasons": out.get("reasons"),
                "model_effective": out.get("model_effective"),
                "provider_effective": out.get("provider_effective"),
                "inference_cost_usd": out.get("inference_cost_usd", 0.0),
                "rubric": out.get("rubric"),
            }
        except Exception as exc:
            logger.warning("langgraph_supervisor_failed: %s", exc)

    fallback = ote.deterministic_supervisor_review(task_id, task_class, evidence, rubric=rubric)
    return {**fallback, "backend": "deterministic_rubric"}


# Backward-compatible exports for legacy actor-critic tests (execution path retired).
AgentState = SupervisorState


def _build_langgraph_agent():
    """Legacy alias: supervisor graph only (actor-critic execution removed in consolidation)."""
    return build_semantic_supervisor_graph()