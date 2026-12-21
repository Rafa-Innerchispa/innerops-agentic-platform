"""Smoke, RBAC, security, provenance, and UI tests for InnerOS Control Center."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from inneros_core_runtime import control_center as cc


class ControlCenterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "cc_test.sqlite3"
        self.safe_root = Path(self.tmp.name) / "safe_files"
        self.safe_root.mkdir()
        (self.safe_root / "report.md").write_text("# Sanitized Report\n", encoding="utf-8")
        (self.safe_root / ".env").write_text("SECRET=never_expose\n", encoding="utf-8")
        private_dir = self.safe_root / "GhostBridge-privado"
        private_dir.mkdir()
        (private_dir / "ha.env").write_text("TOKEN=never_expose\n", encoding="utf-8")

        self._prev_env = {
            k: os.environ.get(k)
            for k in (
                "INNEROS_CC_OWNER_TOKEN",
                "INNEROS_CC_OPERATOR_TOKEN",
                "INNEROS_CC_CLIENT_TOKEN",
                "INNEROS_CC_FILE_ROOTS",
                "INNEROS_CC_DB_PATH",
            )
        }
        self.owner_tok = "cc-owner-secret-001"
        self.op_tok = "cc-operator-secret-002"
        self.client_tok = "cc-client-secret-003"
        os.environ["INNEROS_CC_OWNER_TOKEN"] = self.owner_tok
        os.environ["INNEROS_CC_OPERATOR_TOKEN"] = self.op_tok
        os.environ["INNEROS_CC_CLIENT_TOKEN"] = self.client_tok
        os.environ["INNEROS_CC_FILE_ROOTS"] = f"studio_outputs={self.safe_root}"
        os.environ["INNEROS_CC_DB_PATH"] = str(self.db_path)

        cc._store_instance = cc.ControlCenterStore(str(self.db_path))
        self._orig_collectors = dict(cc._node_collectors)
        cc._node_collectors["intel"] = lambda: {
            "node_id": "intel",
            "label": "Intel Primary Node",
            "hostname": "intel-test",
            "role": "control_plane_&_studio",
            "provenance": "LIVE",
            "observed_at": "2026-12-01T00:00:00+00:00",
            "cpu": {"cores": 8, "load_1m": 0.5, "load_5m": 0.4, "load_15m": 0.3},
            "ram": {"total_gb": 31.0, "used_gb": 10.0, "available_gb": 21.0, "percent": 32.3},
            "disk": {"total_gb": 877.0, "used_gb": 420.0, "free_gb": 457.0, "percent": 47.9},
            "gpu": {"available": True, "vendor": "NVIDIA", "name": "RTX 3060", "vram_used_gb": 0.5, "vram_total_gb": 12.0, "vram_percent": 4.2, "temperature_c": 45.0},
            "services": [{"id": "portal", "name": "Portal", "ok": True, "http_status": 200, "provenance": "LIVE"}],
            "services_summary": "1/1 healthy",
        }
        cc._node_collectors["amd"] = lambda: {
            "node_id": "amd",
            "label": "AMD AI Compute Node",
            "hostname": "amd-test",
            "role": "llm_single_writer_&_compute",
            "provenance": "OFFLINE",
            "observed_at": "2026-12-01T00:00:00+00:00",
            "cpu": {"cores": 0, "load_1m": 0.0, "load_5m": 0.0, "load_15m": 0.0},
            "ram": {"total_gb": 0.0, "used_gb": 0.0, "available_gb": 0.0, "percent": 0.0},
            "disk": {"total_gb": 0.0, "used_gb": 0.0, "free_gb": 0.0, "percent": 0.0},
            "gpu": {"available": False, "reason": "peer_offline"},
            "vllm_models": [],
            "services": [],
            "services_summary": "0/0 (peer unreachable)",
        }

        self.client = TestClient(cc.create_control_center_app())

    def tearDown(self) -> None:
        cc._node_collectors.clear()
        cc._node_collectors.update(self._orig_collectors)
        cc._store_instance = None
        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_livez_minimal_and_protected_routes_fail_closed(self) -> None:
        r = self.client.get("/api/control-center/livez")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"status": "ok"})

        for path in (
            "/api/control-center/me",
            "/api/control-center/overview",
            "/api/control-center/nodes",
            "/api/control-center/mcp",
            "/api/control-center/files",
            "/api/control-center/audit",
        ):
            self.assertEqual(self.client.get(path).status_code, 401, path)
            self.assertEqual(self.client.get(f"{path}?token={self.owner_tok}").status_code, 400, path)

        # Unconfigured tokens -> 503 fail-closed
        for k in ("INNEROS_CC_OWNER_TOKEN", "INNEROS_CC_OPERATOR_TOKEN", "INNEROS_CC_CLIENT_TOKEN"):
            os.environ.pop(k, None)
        self.assertEqual(self.client.get("/api/control-center/overview").status_code, 503)

    def test_rbac_enforcement_client_operator_owner(self) -> None:
        # Client sees tenant-scoped overview, blocked from operator endpoints (403)
        c_ov = self.client.get(
            "/api/control-center/overview",
            headers={"X-InnerOS-Token": self.client_tok, "X-InnerOS-Tenant": "acme"},
        )
        self.assertEqual(c_ov.status_code, 200)
        self.assertEqual(c_ov.json()["scope"], "tenant_client")
        self.assertEqual(c_ov.json()["tenant_id"], "acme")
        self.assertEqual(
            self.client.get("/api/control-center/nodes", headers={"X-InnerOS-Token": self.client_tok}).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/control-center/files", headers={"X-InnerOS-Token": self.client_tok}).status_code,
            403,
        )

        # Operator sees honest dual-node provenance (STALE when AMD is OFFLINE — never faked LIVE!)
        op_ov = self.client.get("/api/control-center/overview", headers={"X-InnerOS-Token": self.op_tok})
        self.assertEqual(op_ov.status_code, 200)
        body = op_ov.json()
        self.assertEqual(body["provenance"], "STALE")
        self.assertEqual(body["nodes"][0]["provenance"], "LIVE")
        self.assertEqual(body["nodes"][1]["provenance"], "OFFLINE")

    def test_human_approval_gate_ttl_rbac_replay_and_audit_chain(self) -> None:
        # Reject TTL > 120 or <= 0
        for bad_ttl in (0, -5, 121, 3600):
            bad = self.client.post(
                "/api/control-center/approvals/request",
                headers={"X-InnerOS-Token": self.op_tok},
                json={"action": "recovery.verify_ledger", "target": "homelab.sqlite3", "node": "amd", "ttl_seconds": bad_ttl},
            )
            self.assertEqual(bad.status_code, 400)

        # Reject non-allowlisted action
        bad_act = self.client.post(
            "/api/control-center/approvals/request",
            headers={"X-InnerOS-Token": self.op_tok},
            json={"action": "shell.exec", "target": "rm -rf /", "node": "intel", "ttl_seconds": 60},
        )
        self.assertEqual(bad_act.status_code, 400)

        # Valid request by operator
        req = self.client.post(
            "/api/control-center/approvals/request",
            headers={"X-InnerOS-Token": self.op_tok},
            json={"action": "recovery.verify_ledger", "target": "homelab.sqlite3", "node": "amd", "ttl_seconds": 90},
        )
        self.assertEqual(req.status_code, 201)
        aid = req.json()["approval_id"]
        nonce = req.json()["nonce"]

        # Operator cannot approve even with spoofed header -> 403
        spoof = self.client.post(
            f"/api/control-center/approvals/{aid}/approve",
            headers={"X-InnerOS-Token": self.op_tok, "X-InnerOS-Role": "owner"},
            json={"nonce": nonce},
        )
        self.assertEqual(spoof.status_code, 403)

        # Owner approves atomically -> 200 with SHA-256 receipt
        appr = self.client.post(
            f"/api/control-center/approvals/{aid}/approve",
            headers={"X-InnerOS-Token": self.owner_tok},
            json={"nonce": nonce, "note": "Verified by owner"},
        )
        self.assertEqual(appr.status_code, 200)
        self.assertEqual(appr.json()["decision"], "APPROVED")
        self.assertEqual(len(appr.json()["receipt_hash"]), 64)

        # Replay approval -> 409 Conflict
        replay = self.client.post(
            f"/api/control-center/approvals/{aid}/approve",
            headers={"X-InnerOS-Token": self.owner_tok},
            json={"nonce": nonce},
        )
        self.assertEqual(replay.status_code, 409)

        # Verify SHA-256 audit chain integrity
        aud = self.client.get("/api/control-center/audit", headers={"X-InnerOS-Token": self.op_tok})
        self.assertEqual(aud.status_code, 200)
        self.assertTrue(aud.json()["chain"]["valid"])
        self.assertGreaterEqual(aud.json()["chain"]["checked"], 2)

    def test_secure_file_explorer_blocks_traversal_and_private_dirs(self) -> None:
        ok = self.client.get(
            "/api/control-center/files?root=studio_outputs",
            headers={"X-InnerOS-Token": self.op_tok},
        )
        self.assertEqual(ok.status_code, 200)
        names = [e["name"] for e in ok.json()["entries"]]
        self.assertIn("report.md", names)
        self.assertNotIn(".env", names)
        self.assertNotIn("GhostBridge-privado", names)

        for bad_path in ("../", "../../etc", ".env", "GhostBridge-privado"):
            r = self.client.get(
                f"/api/control-center/files?root=studio_outputs&path={bad_path}",
                headers={"X-InnerOS-Token": self.op_tok},
            )
            self.assertEqual(r.status_code, 403, bad_path)

        # Unknown root -> 403
        self.assertEqual(
            self.client.get("/api/control-center/files?root=etc", headers={"X-InnerOS-Token": self.op_tok}).status_code,
            403,
        )

    def test_logs_endpoint_enforces_unit_allowlist(self) -> None:
        self.assertEqual(
            self.client.get("/api/control-center/logs/sshd.service", headers={"X-InnerOS-Token": self.op_tok}).status_code,
            403,
        )

    def test_ui_assets_served_and_safe_no_innerhtml(self) -> None:
        html = self.client.get("/control-center")
        self.assertEqual(html.status_code, 200)
        self.assertIn("InnerOS", html.text)
        self.assertNotIn("innerHTML", html.text)

        js = self.client.get("/control-center/assets/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertNotIn("innerHTML", js.text)
        self.assertNotIn("localStorage", js.text)
        self.assertNotIn("sessionStorage", js.text)
        self.assertNotIn("document.cookie", js.text)

    def test_ops_routes_hardening_blocks_unauthenticated_ops_and_keeps_health_open(self) -> None:
        from fastapi import FastAPI
        from inneros_core_runtime import ops_routes

        ops_app = FastAPI()
        ops_app.include_router(ops_routes.router)
        c = TestClient(ops_app)
        self.assertEqual(c.get("/api/ops/health").status_code, 200)
        self.assertEqual(c.get("/api/ops/fleet").status_code, 401)
        self.assertEqual(c.post("/api/ops/watchdog/run").status_code, 401)
        self.assertEqual(c.post("/api/ops/services/restart", json={"unit": "ralfia-mcp.service"}).status_code, 401)
        self.assertEqual(c.get("/api/ops/fleet?token=leaked").status_code, 400)

    def test_symmetric_hosted_node_metadata_and_override(self) -> None:
        prev = os.environ.get("INNEROS_CC_HOST_NODE")
        try:
            os.environ["INNEROS_CC_HOST_NODE"] = "amd"
            self.assertEqual(cc._current_node_id(), "amd")
            me = self.client.get("/api/control-center/me", headers={"X-InnerOS-Token": self.op_tok})
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["hosted_node"], "amd")
            self.assertTrue(bool(me.json()["hosted_on"]))

            ov = self.client.get("/api/control-center/overview", headers={"X-InnerOS-Token": self.op_tok})
            self.assertEqual(ov.status_code, 200)
            self.assertEqual(ov.json()["hosted_node"], "amd")

            os.environ["INNEROS_CC_HOST_NODE"] = "intel"
            self.assertEqual(cc._current_node_id(), "intel")
            self.assertEqual(
                self.client.get("/api/control-center/me", headers={"X-InnerOS-Token": self.op_tok}).json()["hosted_node"],
                "intel",
            )
        finally:
            if prev is None:
                os.environ.pop("INNEROS_CC_HOST_NODE", None)
            else:
                os.environ["INNEROS_CC_HOST_NODE"] = prev


if __name__ == "__main__":
    unittest.main()
