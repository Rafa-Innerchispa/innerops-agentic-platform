"""Read-only executor for operational capability_runtime OPS tasks.

Matrix internals were admitted on lane capability_runtime with repo_optional,
then failed closed because no runner was bound. This module binds that lane to
real host/agent probes and keeps business blockers fail-closed.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any


def _haystack(task: dict[str, Any]) -> str:
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    return " ".join(
        [
            str(task.get("title") or ""),
            str(task.get("objective") or ""),
            str(payload.get("process_probe") or ""),
            str(payload.get("intent") or ""),
        ]
    ).lower()


def _http_json(url: str, timeout: float = 6.0) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        data = json.loads(raw) if raw.strip().startswith("{") or raw.strip().startswith("[") else {"raw": raw[:300]}
        return {"ok": True, "status": 200, "data": data}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}


def run_capability_runtime(task: dict[str, Any]) -> dict[str, Any]:
    text = _haystack(task)
    evidence: dict[str, Any] = {"probe": "capability_runtime", "haystack": text[:240]}

    business_blockers = (
        ("quote dry_run", "client_not_found"),
        ("invoice dry_run", "client_not_found"),
        ("report dry_run", "client_not_found"),
        ("cotizaci", "client_not_found"),
        ("factura dry_run", "client_not_found"),
        ("informe dry_run", "client_not_found"),
        ("linkedin", "linkedin_token_or_author_missing"),
        ("contifico", "contifico_or_client_not_ready"),
        ("contífico", "contifico_or_client_not_ready"),
    )
    for marker, reason in business_blockers:
        if marker in text:
            return {
                "ok": False,
                "blocked": True,
                "reason": reason,
                "response": f"capability_runtime business_blocker:{reason}",
                "test_results": {"exit_code": 2, "ok": False, "reason": reason},
                "evidence": evidence,
                "read_only": True,
            }

    if "service guardian" in text or "guardian" in text:
        try:
            from raphiia_openai.agents import ag42_service_guardian as ag42

            out = ag42.run_service_guardian(notify=False)
        except Exception as exc:
            out = {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}
        ok = bool(out.get("ok") or out.get("health_ok"))
        evidence["guardian"] = {k: out.get(k) for k in list(out)[:12]} if isinstance(out, dict) else {"raw": str(out)[:200]}
        return _result(ok, "service_guardian", evidence, None if ok else "guardian_health_not_ok")

    if "hackathon" in text:
        try:
            from inneros_core_runtime.agents import ag53_hackathon_agent as ag53

            out = ag53.agent_hackathon_status()
        except Exception as exc:
            out = {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}
        ok = bool(isinstance(out, dict) and out.get("ok", True) and not out.get("error"))
        evidence["hackathon"] = out if isinstance(out, dict) else {"raw": str(out)[:200]}
        return _result(ok, "hackathon_status", evidence, None if ok else "hackathon_status_failed")

    if "local model" in text or "model router" in text or "vllm" in text:
        amd = _http_json("http://192.168.1.5:8000/v1/models")
        intel = _http_json("http://127.0.0.1:18000/v1/models")
        evidence["amd_vllm"] = {"ok": amd.get("ok"), "error": amd.get("error")}
        evidence["intel_tunnel"] = {"ok": intel.get("ok"), "error": intel.get("error")}
        ok = bool(amd.get("ok") or intel.get("ok"))
        return _result(ok, "local_model_router", evidence, None if ok else "vllm_unreachable")

    # Default operational probe: Mongo + local coordination process are enough
    # to prove the runtime plane is alive without mutating host state.
    mongo_ok = False
    try:
        from raphiia_openai import mongo_store

        mongo_store.get_db().command("ping")
        mongo_ok = True
    except Exception as exc:
        evidence["mongo_error"] = str(exc)[:160]
    vllm = _http_json("http://127.0.0.1:18000/v1/models")
    if not vllm.get("ok"):
        vllm = _http_json("http://192.168.1.5:8000/v1/models")
    evidence["mongo_ok"] = mongo_ok
    evidence["vllm_ok"] = bool(vllm.get("ok"))
    ok = mongo_ok
    return _result(ok, "runtime_health", evidence, None if ok else "mongo_ping_failed")


def _result(ok: bool, probe: str, evidence: dict[str, Any], reason: str | None) -> dict[str, Any]:
    evidence["probe"] = probe
    return {
        "ok": ok,
        "blocked": not ok,
        "reason": reason,
        "response": f"capability_runtime:{probe}:{'ok' if ok else reason}",
        "test_results": {"exit_code": 0 if ok else 1, "ok": ok, "reason": reason, "probe": probe},
        "evidence": evidence,
        "read_only": True,
    }
