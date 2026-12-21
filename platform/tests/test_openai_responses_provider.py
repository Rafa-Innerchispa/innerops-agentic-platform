"""Tests for Qwen-first + budget-guarded OpenAI Responses API escalation provider."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from concurrent.futures import ThreadPoolExecutor
from inneros_core_runtime.openai_responses_provider import (
    HARD_MAX_OUTPUT_TOKENS,
    BudgetExceededError,
    MissingOpenAIKeyError,
    assist_dev,
    call_openai_responses,
    estimate_cost_usd,
    get_budget_status,
    list_authorized_models,
)


def test_missing_openai_key_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "inneros_core_runtime.openai_responses_provider.resolve_openai_api_key",
        lambda: "",
    )
    with pytest.raises(MissingOpenAIKeyError):
        call_openai_responses("print hello", budget_db_path=tmp_path / "b.db")


def test_openai_responses_caps_output_tokens_logs_cost_and_enforces_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-redacted-only")
    monkeypatch.setenv("INNEROS_OPENAI_MAX_USD", "1.00")
    monkeypatch.setenv("INNEROS_OPENAI_MAX_CALLS_PER_DAY", "2")
    seen: dict = {}

    def fake_transport(req, timeout: int) -> dict:
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data.decode("utf-8"))
        return {
            "id": "resp_test_123",
            "model": "gpt-4.1-mini",
            "output_text": "def add(a: int, b: int) -> int:\n    return a + b",
            "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        }

    log_file = tmp_path / "usage.jsonl"
    db_file = tmp_path / "budget.db"
    res = assist_dev(
        "Write add(a, b) in Python",
        project="living-lab",
        escalate=True,
        max_output_tokens=99999,
        transport=fake_transport,
        usage_log_path=log_file,
        budget_db_path=db_file,
    )
    assert res["ok"] is True
    assert res["provider"] == "openai_responses_api"
    assert res["response_id"] == "resp_test_123"
    assert res["estimated_cost_usd"] > 0.0
    assert seen["url"] == "https://api.openai.com/v1/responses"
    assert seen["body"]["max_output_tokens"] == HARD_MAX_OUTPUT_TOKENS
    assert seen["body"]["store"] is False

    # Second call succeeds; third call blocked by daily call limit (=2)
    assist_dev("2nd", escalate=True, transport=fake_transport, usage_log_path=log_file, budget_db_path=db_file)
    status = get_budget_status(db_file)
    assert status["calls_today"] == 2
    assert status["remaining_calls_today"] == 0
    with pytest.raises(BudgetExceededError):
        assist_dev("3rd", escalate=True, transport=fake_transport, usage_log_path=log_file, budget_db_path=db_file)


def test_qwen_first_skips_openai_when_escalate_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "inneros_core_runtime.openai_responses_provider.call_qwen_local",
        lambda prompt, max_tokens=256: {
            "ok": True,
            "provider": "qwen_amd_local",
            "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "text": "ok",
            "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            "latency_ms": 42.0,
            "estimated_cost_usd": 0.0,
        },
    )
    log_file = tmp_path / "usage.jsonl"
    res = assist_dev("ping", project="living-lab", escalate=False, usage_log_path=log_file, budget_db_path=tmp_path / "b.db")
    assert res["provider"] == "qwen_amd_local"
    assert res["estimated_cost_usd"] == 0.0


def test_pricing_mini_cheaper_than_full_even_with_date_suffix() -> None:
    mini_cost = estimate_cost_usd("gpt-4.1-mini-2025-04-14", 1000, 1000)
    full_cost = estimate_cost_usd("gpt-4.1-2025-04-14", 1000, 1000)
    assert mini_cost < full_cost
    assert mini_cost == pytest.approx((0.40 + 1.60) / 1000.0)
    assert full_cost == pytest.approx((2.00 + 8.00) / 1000.0)


def test_authorized_models_qwen_first_and_no_codex() -> None:
    models = list_authorized_models()
    assert models[0]["provider"] == "qwen_amd_local"
    assert models[0]["default"] is True
    assert all("codex" not in m["id"].lower() for m in models)
    with pytest.raises(ValueError):
        call_openai_responses("test", model="gpt-5.3-codex", api_key="sk-test")


def test_concurrent_calls_enforce_daily_limit_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-redacted-only")
    monkeypatch.setenv("INNEROS_OPENAI_MAX_USD", "5.00")
    monkeypatch.setenv("INNEROS_OPENAI_MAX_CALLS_PER_DAY", "3")
    db_file = tmp_path / "concurrent_budget.db"
    log_file = tmp_path / "concurrent_usage.jsonl"

    def slow_fake_transport(req, timeout: int) -> dict:
        import time
        time.sleep(0.05)
        return {
            "id": "resp_concurrent",
            "model": "gpt-4.1-mini-2025-04-14",
            "output_text": "ok",
            "usage": {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
        }

    def worker(i: int) -> str:
        try:
            assist_dev(
                f"prompt {i}",
                escalate=True,
                transport=slow_fake_transport,
                usage_log_path=log_file,
                budget_db_path=db_file,
            )
            return "ok"
        except BudgetExceededError:
            return "blocked"

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(worker, range(10)))

    assert outcomes.count("ok") == 3
    assert outcomes.count("blocked") == 7
    status = get_budget_status(db_file)
    assert status["calls_today"] == 3
    assert status["remaining_calls_today"] == 0


def test_dev_swarm_selector_and_explicit_escalation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from inneros_core_runtime.local_model_router import get_dev_model_selector, route_ai_task

    monkeypatch.setenv("INNEROS_OPENAI_BUDGET_DB", str(tmp_path / "sel.db"))
    sel = get_dev_model_selector()
    assert sel["ok"] is True
    assert sel["default_provider"] == "qwen_amd_local"
    assert sel["models"][0]["provider"] == "qwen_amd_local"
    assert any(m["id"] == "gpt-6-luna" for m in sel["models"])

    local_route = route_ai_task("Simple helper", "Implement add(a, b)", task_type="coding")
    assert local_route["decision"] == "execute_local"

    premium_route = route_ai_task("Hero layout", "Polish visual design", task_type="design_premium")
    assert premium_route["runtime"] == "openai_responses_api"
    assert premium_route["decision"] == "execute_external"
    assert premium_route["local_model"] == "gpt-6-luna"


def test_central_resource_overview_has_all_providers_and_no_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    import types

    monkeypatch.setenv("INNEROS_OPENAI_BUDGET_DB", str(tmp_path / "ov.db"))
    # Stub raphiia_openai subimports if not installed in this isolated venv
    for mod in (
        "raphiia_openai",
        "raphiia_openai.funding_registry",
        "raphiia_openai.mongo_store",
        "raphiia_openai.digitalocean_amd_provider",
        "raphiia_openai.gemini_runtime",
        "raphiia_openai.local_discord_plane",
        "raphiia_openai.local_gitlab_plane",
        "raphiia_openai.assemblyai_provider",
        "raphiia_openai.boson_provider",
        "raphiia_openai.meta_model_provider",
        "raphiia_openai.provider_onboarding_plane",
    ):
        sys.modules.setdefault(mod, types.ModuleType(mod))

    from inneros_core_runtime.resource_fabric import get_central_resource_overview

    overview = get_central_resource_overview()
    assert overview["ok"] is True
    providers = [r["provider"] for r in overview["resources"]]
    assert any("Qwen AMD" in p for p in providers)
    assert "openai-responses-api" in providers
    assert any("Gemini" in p for p in providers)
    assert any("Vertex" in p for p in providers)
    required_keys = {
        "provider", "account_and_project", "available_models", "balance_or_quota",
        "expiry", "cumulative_usage", "limits", "auth_status", "last_real_test",
    }
    for row in overview["resources"]:
        assert required_keys.issubset(row.keys())
        assert "sk-" not in str(row)
        assert "AIza" not in str(row)


def test_max_cost_prereservation_and_reconciliation_under_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-redacted-only")
    # Tight USD cap: max reservation for gpt-4.1 (~$0.002+ per call with max_output_tokens=256) allows at most 1 call.
    monkeypatch.setenv("INNEROS_OPENAI_MAX_USD", "0.004")
    monkeypatch.setenv("INNEROS_OPENAI_MAX_CALLS_PER_DAY", "100")
    db_file = tmp_path / "usd_cap.db"
    log_file = tmp_path / "usd_cap.jsonl"

    def slow_fake_transport(req, timeout: int) -> dict:
        import time
        time.sleep(0.05)
        return {
            "id": "resp_usd_cap",
            "model": "gpt-4.1",
            "output_text": "ok",
            "usage": {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
        }

    def worker(i: int) -> str:
        try:
            assist_dev(
                f"prompt {i}",
                escalate=True,
                openai_model="gpt-4.1",
                max_output_tokens=256,
                transport=slow_fake_transport,
                usage_log_path=log_file,
                budget_db_path=db_file,
            )
            return "ok"
        except BudgetExceededError:
            return "blocked"

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(worker, range(6)))

    assert outcomes.count("ok") == 1
    assert outcomes.count("blocked") == 5
    # Reconciled actual cost is much smaller than reserved max
    status = get_budget_status(db_file)
    assert status["cumulative_usd"] < 0.001
    assert status["max_usd"] == 0.004
    assert status["max_calls_per_day"] == 100


def test_reversible_mongo_failover_to_sqlite_and_configurable_20_usd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INNEROS_OPENAI_MAX_USD", "20")
    monkeypatch.setenv("INNEROS_OPENAI_MAX_CALLS_PER_DAY", "100")
    monkeypatch.setenv("INNEROS_OPENAI_BUDGET_DB", str(tmp_path / "fallback.db"))
    monkeypatch.setattr("inneros_core_runtime.openai_responses_provider._mongo_budget_handles", lambda: (None, None))
    # Fail-closed when shared Mongo budget is unreachable and no offline slice is allocated
    status = get_budget_status()
    assert status["backend"] == "sqlite_local"
    assert status["max_usd"] == 0.0
    assert status["max_calls_per_day"] == 0
    with pytest.raises(BudgetExceededError):
        call_openai_responses("test", api_key="sk-test", budget_db_path=None)

    # Pre-allocated offline slice only (never full $5/$20 global budget per node)
    monkeypatch.setenv("INNEROS_OPENAI_OFFLINE_SLICE_USD", "0.25")
    monkeypatch.setenv("INNEROS_OPENAI_OFFLINE_SLICE_CALLS", "2")
    slice_status = get_budget_status()
    assert slice_status["max_usd"] == 0.25
    assert slice_status["max_calls_per_day"] == 2


def test_mongo_drop_mid_inference_and_idempotent_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from inneros_core_runtime.openai_responses_provider import (
        _commit_budget_slot,
        reconcile_pending_mongo_slots,
    )

    monkeypatch.setenv("INNEROS_OPENAI_BUDGET_DB", str(tmp_path / "reconcile.db"))

    class FakeStateCol:
        def __init__(self) -> None:
            self.doc = {"_id": "global_budget", "reserved_plus_committed_usd": 0.01, "calls_today": 1, "applied_commit_ids": []}

        def update_one(self, filt, upd, upsert=False):
            if "applied_commit_ids" in filt and filt["applied_commit_ids"].get("$ne") in self.doc["applied_commit_ids"]:
                return
            if "$inc" in upd:
                for k, v in upd["$inc"].items():
                    self.doc[k] = round(self.doc.get(k, 0.0) + v, 8)
            if "$addToSet" in upd:
                for k, v in upd["$addToSet"].items():
                    self.doc.setdefault(k, []).append(v)

    class FakeLedgerCol:
        def __init__(self, fail_commit: bool = True) -> None:
            self.fail_commit = fail_commit
            self.docs = {"slot_1": {"_id": "slot_1", "status": "reserved", "estimated_cost_usd": 0.01, "balance_applied": False}}

        def find_one_and_update(self, filt, upd):
            if self.fail_commit:
                raise ConnectionError("Mongo dropped mid-inference")
            doc = self.docs.get(filt["_id"])
            if not doc or doc.get("balance_applied") is True:
                return None
            prev = dict(doc)
            doc.update(upd["$set"])
            return prev

        def update_one(self, filt, upd):
            doc = self.docs.get(filt["_id"])
            if doc and "$set" in upd:
                doc.update(upd["$set"])

    state = FakeStateCol()
    ledger = FakeLedgerCol(fail_commit=True)
    monkeypatch.setattr("inneros_core_runtime.openai_responses_provider._mongo_budget_handles", lambda: (state, ledger))

    # 1. Commit fails because Mongo dropped -> queued locally
    _commit_budget_slot(
        ("mongo", "slot_1", 0.01),
        {
            "ts_utc": "2026-12-14T18:55:00Z",
            "project": "living-lab",
            "model": "gpt-4.1-mini",
            "response_id": "resp_rec_1",
            "usage": {"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
            "estimated_cost_usd": 0.0005,
            "latency_ms": 120.0,
        },
    )
    assert state.doc["reserved_plus_committed_usd"] == 0.01

    # 2. Mongo recovers -> idempotent reconciliation adjusts reserved 0.01 -> actual 0.0005
    ledger.fail_commit = False
    r1 = reconcile_pending_mongo_slots()
    assert r1 == {"ok": True, "reconciled": 1}
    assert state.doc["reserved_plus_committed_usd"] == pytest.approx(0.0005)
    # 3. Running reconciliation again is idempotent (no double-count)
    r2 = reconcile_pending_mongo_slots()
    assert r2 == {"ok": True, "reconciled": 0}
    assert state.doc["reserved_plus_committed_usd"] == pytest.approx(0.0005)


def test_google_services_oauth_vault_and_auto_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    vault_store: dict[tuple[str, str], str] = {}

    fake_ov = types.ModuleType("inneros_core_runtime.owner_vault")
    fake_ov.save_owner_credential = lambda *, key, secret, category="general", label="", actor="RAFAEL": (
        vault_store.__setitem__((category, key), secret) or {"ok": True, "vault_id": f"cred_{category}_{key}"}
    )
    fake_ov.get_owner_credential = lambda key, category="general", reveal=False: {
        "value": vault_store.get((category, key), "")
    }
    import inneros_core_runtime
    monkeypatch.setitem(sys.modules, "inneros_core_runtime.owner_vault", fake_ov)
    monkeypatch.setattr(inneros_core_runtime, "owner_vault", fake_ov, raising=False)

    fake_va = types.ModuleType("inneros_core_runtime.voice_auth")
    fake_va._oauth_client_id = lambda: "client-123.apps.googleusercontent.com"
    fake_va._oauth_client_secret = lambda: "secret-xyz"
    fake_va._oauth_redirect_uri = lambda: "https://voz.pcdoctor.ai/api/voice/auth/google/callback"
    fake_va._sign = lambda p: f"{p}.sig"
    fake_va._unsign = lambda s: json.loads(s.rsplit(".", 1)[0]) if "." in s else None
    monkeypatch.setitem(sys.modules, "inneros_core_runtime.voice_auth", fake_va)
    monkeypatch.setattr(inneros_core_runtime, "voice_auth", fake_va, raising=False)

    from inneros_core_runtime import google_services_oauth as gso

    url = gso.build_google_services_consent_url("pcdoctorgye@gmail.com")
    assert "access_type=offline" in url
    assert "prompt=consent" in url
    assert "login_hint=pcdoctorgye%40gmail.com" in url

    class FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    def fake_post(u, data=None, timeout=30.0):
        if data.get("grant_type") == "authorization_code":
            return FakeResp(200, {"access_token": "tok_1", "refresh_token": "ref_1", "expires_in": 10})
        return FakeResp(200, {"access_token": "tok_refreshed", "expires_in": 3600})

    def fake_get(u, headers=None, timeout=15.0):
        return FakeResp(200, {"email": "pcdoctorgye@gmail.com"})

    stored = gso.exchange_and_store_services_tokens("code_abc", http_post=fake_post, http_get=fake_get)
    assert stored["ok"] is True
    assert stored["has_refresh_token"] is True

    # Force expiry in Vault and verify auto-refresh uses refresh_token
    saved_bundle = json.loads(vault_store[("google_oauth_services", "pcdoctorgye@gmail.com_tokens")])
    saved_bundle["expires_at"] = 1
    vault_store[("google_oauth_services", "pcdoctorgye@gmail.com_tokens")] = json.dumps(saved_bundle)

    refreshed = gso.get_valid_access_token("pcdoctorgye@gmail.com", http_post=fake_post)
    assert refreshed == "tok_refreshed"


def test_canonical_profile_card_and_openai_agents_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from inneros_core_runtime.agents.canonical_profiles import (
        audit_all_agents,
        build_canonical_a2a_card,
        build_canonical_profile,
        build_executor_instructions,
    )
    from inneros_core_runtime import openai_agents_adapter as oaa

    prof = build_canonical_profile("AG-45")
    assert prof["schema"] == "inneros.agent_profile.v1"
    assert prof["identity"]["agent_id"] == "AG-45"
    assert prof["execution_policy"]["local_first"] is True

    instr = build_executor_instructions("AG-45")
    assert "AG-45" in instr
    assert "local_first=True" in instr

    card = build_canonical_a2a_card("AG-45")
    assert card["url"] == "inneros://a2a/ag-45"
    assert card["metadata"]["canonical_schema"] == "inneros.agent_profile.v1"

    rows = audit_all_agents()
    assert len(rows) >= 60

    monkeypatch.setattr(oaa, "_agents_collection", lambda: None)
    reg = oaa.register_or_update_agent_definition("AG-45", sync_external=False)
    assert reg["ok"] is True
    assert reg["definition"]["inneros_agent_id"] == "AG-45"
    assert reg["definition"]["execution_mode"] == "self_hosted"

    # Only AG-45 is allowlisted for external Agents API
    with pytest.raises(PermissionError):
        oaa.register_or_update_agent_definition("AG-01", sync_external=False)

    # Self-hosted session spec enforces isolated workspace and requires owner_authorized=True
    spec = oaa.prepare_self_hosted_session_spec(
        "AG-45",
        "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/Rafa-Innerchispa__innerops-agentic-platform/antigravity__openai-responses-dev-20261211",
    )
    assert spec["beta_header"] == "agents=v1"
    assert spec["payload"]["environment"]["type"] == "self_hosted"
    with pytest.raises(ValueError):
        oaa.prepare_self_hosted_session_spec("AG-45", "/etc")
    with pytest.raises(PermissionError):
        oaa.start_self_hosted_session(
            "AG-45",
            "/home/rlopez/inneros/inneros_core/var/local_execution/worktrees/Rafa-Innerchispa__innerops-agentic-platform/antigravity__openai-responses-dev-20261211",
            owner_authorized=False,
        )

    monkeypatch.setattr(
        oaa,
        "assist_dev",
        lambda prompt, **kw: {
            "ok": True,
            "provider": "qwen_amd_local",
            "model": "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ",
            "text": "canary_ok",
            "estimated_cost_usd": 0.0,
        },
    )
    sess = oaa.run_agent_session("AG-45", "inspect repo", escalate=False, budget_db_path=tmp_path / "b.db")
    assert sess["ok"] is True
    assert sess["inneros_agent_id"] == "AG-45"
    assert sess["estimated_cost_usd"] == 0.0
