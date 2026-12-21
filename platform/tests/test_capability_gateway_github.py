"""Unit and security regression tests for governed GitHub repository capabilities."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from inneros_core_runtime import capability_gateway as cg
from inneros_core_runtime import capability_gateway_github as gh_cap
from inneros_core_runtime import github_authorization as gh_auth


class CapabilityGatewayGithubTests(unittest.TestCase):
    def setUp(self) -> None:
        gh_auth._MEMORY_GRANTS.clear()

    def test_all_four_github_capabilities_registered_and_searchable(self) -> None:
        hits = cg.capability_search("github.repo", max_results=20)
        results = hits if isinstance(hits, list) else (hits.get("capabilities") or hits.get("results") or [])
        ids = {h.get("capability_id") for h in results}
        expected = {
            "github.repo.status.v1",
            "github.repo.create.private.v1",
            "github.repo.authorization.v1",
            "github.repo.visibility.v1",
        }
        self.assertTrue(expected.issubset(ids), f"missing: {expected - ids}")

        for cid in expected:
            desc = cg.capability_describe(cid)
            self.assertTrue(desc.get("ok", True))
            manifest = desc.get("capability") or desc
            self.assertEqual(manifest.get("capability_id"), cid)

    @patch.object(gh_cap.local_github_plane, "shutil_which", return_value="/usr/bin/gh")
    @patch.object(gh_cap.local_github_plane, "_run")
    def test_status_read_only_existing_and_missing(self, mock_run, _which) -> None:
        mock_run.return_value = {
            "ok": True,
            "stdout": json.dumps(
                {
                    "nameWithOwner": "Rafa-Innerchispa/inneros-buildings-access-one",
                    "url": "https://github.com/Rafa-Innerchispa/inneros-buildings-access-one",
                    "isPrivate": True,
                    "defaultBranchRef": {"name": "main"},
                    "description": "Private product repo",
                }
            ),
        }
        out = gh_cap.github_repo_status_handler(
            {"owner": "Rafa-Innerchispa", "name": "inneros-buildings-access-one"}, {}
        )
        self.assertTrue(out["ok"])
        self.assertTrue(out["exists"])
        self.assertTrue(out["private"])

        mock_run.return_value = {"ok": False, "stdout": "", "stderr": "not found"}
        missing = gh_cap.github_repo_status_handler(
            {"owner": "Rafa-Innerchispa", "name": "inneros-buildings-access-one"}, {}
        )
        self.assertTrue(missing["ok"])
        self.assertFalse(missing["exists"])

        bad_owner = gh_cap.github_repo_status_handler(
            {"owner": "untrusted-org", "name": "inneros-buildings-access-one"}, {}
        )
        self.assertFalse(bad_owner["ok"])
        self.assertEqual(bad_owner["error"], "INVALID_SCOPE")

    def test_create_private_dry_run_and_deny_without_grant(self) -> None:
        dry = gh_cap.github_repo_create_private_handler(
            {"owner": "Rafa-Innerchispa", "name": "inneros-buildings-access-one", "dry_run": True}, {}
        )
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])
        self.assertTrue(dry["enforced_private"])
        self.assertTrue(dry["auth_required"])

        with patch.object(gh_cap.local_github_plane, "create_github_repo") as create_mock:
            denied = gh_cap.github_repo_create_private_handler(
                {"owner": "Rafa-Innerchispa", "name": "inneros-buildings-access-one", "actor": "chatgpt"}, {}
            )
            self.assertFalse(denied["ok"])
            self.assertEqual(denied["status"], 403)
            self.assertEqual(denied["error"], "UNAUTHORIZED_MISSING_GRANT")
            create_mock.assert_not_called()

    @patch.object(gh_auth.mongo_store, "get_db", side_effect=RuntimeError("offline-unit-test"))
    def test_one_time_grant_actor_scope_ttl_and_replay_protection(self, _db) -> None:
        # Reject short token for chatgpt actor
        bad_tok = gh_auth.request_github_authorization(
            owner="Rafa-Innerchispa",
            repo="inneros-buildings-access-one",
            actor="chatgpt",
            approval_token="short",
        )
        self.assertFalse(bad_tok["ok"])
        self.assertEqual(bad_tok["error"], "OWNER_APPROVAL_REQUIRED")

        # Reject public visibility grant
        bad_vis = gh_auth.request_github_authorization(
            owner="Rafa-Innerchispa",
            repo="inneros-buildings-access-one",
            visibility="public",
            actor="chatgpt",
            approval_token="owner-approved-token-2026",
        )
        self.assertFalse(bad_vis["ok"])
        self.assertEqual(bad_vis["error"], "PUBLIC_VISIBILITY_PROHIBITED")

        # Issue valid one-time grant bound to chatgpt + owner + repo + private + TTL
        issued = gh_auth.request_github_authorization(
            owner="Rafa-Innerchispa",
            repo="inneros-buildings-access-one",
            visibility="private",
            actor="chatgpt",
            ttl_minutes=20,
            approval_token="owner-approved-token-2026",
        )
        self.assertTrue(issued["ok"])
        auth_id = issued["auth_id"]
        self.assertNotIn("owner-approved-token-2026", json.dumps(issued))
        self.assertNotIn("owner-approved-token-2026", json.dumps(gh_auth._MEMORY_GRANTS[auth_id]))

        # Wrong actor rejected
        wrong_actor = gh_auth.validate_github_authorization(
            auth_id=auth_id, actor="other-agent", owner="Rafa-Innerchispa", repo="inneros-buildings-access-one"
        )
        self.assertFalse(wrong_actor["ok"])
        self.assertEqual(wrong_actor["error"], "GRANT_ACTOR_MISMATCH")

        # Wrong repo rejected
        wrong_repo = gh_auth.validate_github_authorization(
            auth_id=auth_id, actor="chatgpt", owner="Rafa-Innerchispa", repo="another-repo"
        )
        self.assertFalse(wrong_repo["ok"])
        self.assertEqual(wrong_repo["error"], "GRANT_SCOPE_MISMATCH")

        # Atomic consume succeeds once and blocks replay
        first_consume = gh_auth.consume_github_authorization(auth_id=auth_id, actor="chatgpt", execution_id="exec_1")
        self.assertTrue(first_consume["ok"])
        replay_consume = gh_auth.consume_github_authorization(auth_id=auth_id, actor="chatgpt", execution_id="exec_2")
        self.assertFalse(replay_consume["ok"])
        self.assertEqual(replay_consume["error"], "GRANT_ALREADY_CONSUMED_OR_REVOKED")

        # Expired TTL rejected
        issued2 = gh_auth.request_github_authorization(
            owner="Rafa-Innerchispa",
            repo="inneros-buildings-access-one",
            actor="chatgpt",
            approval_token="owner-approved-token-2026",
        )
        aid2 = issued2["auth_id"]
        gh_auth._MEMORY_GRANTS[aid2]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        expired = gh_auth.validate_github_authorization(
            auth_id=aid2, actor="chatgpt", owner="Rafa-Innerchispa", repo="inneros-buildings-access-one"
        )
        self.assertFalse(expired["ok"])
        self.assertEqual(expired["error"], "GRANT_EXPIRED")

    @patch.object(gh_auth.mongo_store, "get_db", side_effect=RuntimeError("offline-unit-test"))
    @patch.object(gh_cap, "github_repo_status_handler")
    @patch.object(gh_cap.local_github_plane, "create_github_repo")
    def test_governed_create_idempotency_and_visibility_verification(self, mock_create, mock_status, _db) -> None:
        # Case 1: repo does not exist yet -> creates private=True and verifies private
        g1 = gh_auth.request_github_authorization(
            owner="Rafa-Innerchispa",
            repo="inneros-buildings-access-one",
            actor="chatgpt",
            approval_token="owner-approved-token-2026",
        )
        mock_status.side_effect = [
            {"ok": True, "exists": False},
            {"ok": True, "exists": True, "private": True, "url": "https://github.com/Rafa-Innerchispa/inneros-buildings-access-one"},
        ]
        mock_create.return_value = {
            "ok": True,
            "repo": "Rafa-Innerchispa/inneros-buildings-access-one",
            "private": True,
            "url": "https://github.com/Rafa-Innerchispa/inneros-buildings-access-one",
        }
        res = gh_cap.github_repo_create_private_handler(
            {
                "owner": "Rafa-Innerchispa",
                "name": "inneros-buildings-access-one",
                "auth_id": g1["auth_id"],
                "actor": "chatgpt",
            },
            {},
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified_private"])
        self.assertTrue(res["verified_exists"])
        mock_create.assert_called_once()
        self.assertTrue(mock_create.call_args.kwargs["private"])

        # Case 2: repo already exists private -> idempotent without calling create_github_repo again
        mock_create.reset_mock()
        g2 = gh_auth.request_github_authorization(
            owner="Rafa-Innerchispa",
            repo="inneros-buildings-access-one",
            actor="chatgpt",
            approval_token="owner-approved-token-2026",
        )
        mock_status.side_effect = None
        mock_status.return_value = {
            "ok": True,
            "exists": True,
            "private": True,
            "url": "https://github.com/Rafa-Innerchispa/inneros-buildings-access-one",
        }
        res2 = gh_cap.github_repo_create_private_handler(
            {
                "owner": "Rafa-Innerchispa",
                "name": "inneros-buildings-access-one",
                "auth_id": g2["auth_id"],
                "actor": "chatgpt",
            },
            {},
        )
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["idempotent"])
        self.assertTrue(res2["already_exists"])
        mock_create.assert_not_called()

    def test_visibility_capability_forbids_public_without_high_risk_token(self) -> None:
        out = gh_cap.github_repo_visibility_handler(
            {"owner": "Rafa-Innerchispa", "name": "inneros-buildings-access-one", "target_visibility": "public"}, {}
        )
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 403)
        self.assertEqual(out["error"], "PUBLIC_TRANSITION_FORBIDDEN")

    @patch.object(gh_auth.mongo_store, "get_db", side_effect=RuntimeError("offline-unit-test"))
    def test_owner_approval_link_lifecycle_without_fabricated_token(self, _db) -> None:
        from urllib.parse import parse_qs, urlparse

        req = gh_cap.github_repo_authorization_handler(
            {
                "action": "request_owner_approval",
                "owner": "Rafa-Innerchispa",
                "name": "innerchispa-governance-compliance",
                "actor": "chatgpt",
                "ttl_minutes": 30,
                "correlation_id": "REVENUE-ENGINE-MCP-UNBLOCK-20261202",
            },
            {},
        )
        self.assertTrue(req["ok"])
        self.assertEqual(req["status"], "pending_owner_approval")
        self.assertEqual(req["visibility"], "private")
        auth_id = req["auth_id"]
        self.assertIn("/owner-ops/github-decide?", req["approve_url"])

        # Pending grant MUST be rejected before owner approval
        pre = gh_auth.validate_github_authorization(
            auth_id=auth_id,
            actor="chatgpt",
            owner="Rafa-Innerchispa",
            repo="innerchispa-governance-compliance",
        )
        self.assertFalse(pre["ok"])
        self.assertEqual(pre["status"], 403)
        self.assertEqual(pre["error"], "GRANT_PENDING_OWNER_APPROVAL")

        # Forged HMAC token MUST be rejected
        qs = parse_qs(urlparse(req["approve_url"]).query)
        forged = gh_auth.decide_github_owner_approval(
            auth_id=auth_id,
            nonce=qs["nonce"][0],
            decision="approve",
            token="00000000000000000000000000000000",
        )
        self.assertFalse(forged["ok"])
        self.assertEqual(forged["error"], "invalid_token")

        # Valid signed owner approve activates grant once
        approved = gh_auth.decide_github_owner_approval(
            auth_id=auth_id,
            nonce=qs["nonce"][0],
            decision="approve",
            token=qs["token"][0],
        )
        self.assertTrue(approved["ok"])
        self.assertEqual(approved["status"], "active")

        # Replay decision MUST fail
        replay_dec = gh_auth.decide_github_owner_approval(
            auth_id=auth_id,
            nonce=qs["nonce"][0],
            decision="approve",
            token=qs["token"][0],
        )
        self.assertFalse(replay_dec["ok"])
        self.assertEqual(replay_dec["error"], "decision_already_resolved")

        # Now validation passes for exact actor/owner/repo/private
        post = gh_auth.validate_github_authorization(
            auth_id=auth_id,
            actor="chatgpt",
            owner="Rafa-Innerchispa",
            repo="innerchispa-governance-compliance",
        )
        self.assertTrue(post["ok"])

    @patch.object(gh_cap, "github_repo_status_handler")
    def test_governed_file_upsert_private_only_and_security_guards(self, mock_status) -> None:
        desc = cg.capability_describe("github.repo.file.upsert.v1")
        self.assertTrue(desc.get("ok"))

        # Dry-run succeeds cleanly
        dry = gh_cap.github_repo_file_upsert_handler(
            {
                "owner": "Rafa-Innerchispa",
                "name": "innerchispa-governance-compliance",
                "path": "docs/GOV-01-contrato.md",
                "content": "# BORRADOR GOV-01\n",
                "message": "docs: add GOV-01 draft",
                "dry_run": True,
            },
            {},
        )
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])

        # Path traversal blocked
        bad_path = gh_cap.github_repo_file_upsert_handler(
            {
                "owner": "Rafa-Innerchispa",
                "name": "innerchispa-governance-compliance",
                "path": "../secrets.txt",
                "content": "hello",
                "message": "bad",
            },
            {},
        )
        self.assertFalse(bad_path["ok"])
        self.assertEqual(bad_path["status"], 400)

        # Secret content blocked
        bad_secret = gh_cap.github_repo_file_upsert_handler(
            {
                "owner": "Rafa-Innerchispa",
                "name": "innerchispa-governance-compliance",
                "path": "docs/test.md",
                "content": "token = ghp_1234567890abcdef1234567890abcdef",
                "message": "bad",
            },
            {},
        )
        self.assertFalse(bad_secret["ok"])
        self.assertEqual(bad_secret["error"], "SECRET_DETECTED")

        # Public repository write forbidden
        mock_status.return_value = {"ok": True, "exists": True, "private": False}
        pub_block = gh_cap.github_repo_file_upsert_handler(
            {
                "owner": "Rafa-Innerchispa",
                "name": "innerchispa-governance-compliance",
                "path": "docs/GOV-01-contrato.md",
                "content": "# Draft",
                "message": "docs: draft",
            },
            {},
        )
        self.assertFalse(pub_block["ok"])
        self.assertEqual(pub_block["status"], 403)
        self.assertEqual(pub_block["error"], "PUBLIC_REPO_WRITE_FORBIDDEN")


if __name__ == "__main__":
    unittest.main()
