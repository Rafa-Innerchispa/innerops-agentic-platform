from __future__ import annotations

import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
if str(PLATFORM) not in sys.path:
    sys.path.insert(0, str(PLATFORM))

from inneros_core_runtime import gitlab_contributor_policy as gcp  # noqa: E402


def test_competition_blocks_foreign_mr(monkeypatch) -> None:
    class FakeGl:
        @staticmethod
        def get_issue(project, iid):
            return {"ok": True, "issue": {"assignees": []}}

        @staticmethod
        def project_api_path(p):
            return "gitlab-org%2Fgitlab"

        @staticmethod
        def _request(method, path, query=None):
            return {
                "ok": True,
                "data": [
                    {
                        "state": "opened",
                        "author": {"username": "otherdev"},
                        "iid": 9,
                        "web_url": "https://gitlab.com/x",
                        "source_branch": "other/9",
                    }
                ],
            }

    import inneros_core_runtime.local_gitlab_plane as gl_mod

    monkeypatch.setattr(gl_mod, "get_issue", FakeGl.get_issue)
    monkeypatch.setattr(gl_mod, "project_api_path", FakeGl.project_api_path)
    monkeypatch.setattr(gl_mod, "_request", FakeGl._request)
    out = gcp.issue_competition_check("gitlab-org/gitlab", 42, author_username="rafagye")
    assert out["ok"] is True
    assert out["contested"] is True
    assert out["safe_to_claim"] is False


def test_competition_allows_clean_issue(monkeypatch) -> None:
    class FakeGl:
        @staticmethod
        def get_issue(project, iid):
            return {"ok": True, "issue": {"assignees": [{"username": "rafagye"}]}}

        @staticmethod
        def project_api_path(p):
            return "gitlab-org%2Fgitlab"

        @staticmethod
        def _request(method, path, query=None):
            return {"ok": True, "data": []}

    import inneros_core_runtime.local_gitlab_plane as gl_mod

    monkeypatch.setattr(gl_mod, "get_issue", FakeGl.get_issue)
    monkeypatch.setattr(gl_mod, "project_api_path", FakeGl.project_api_path)
    monkeypatch.setattr(gl_mod, "_request", FakeGl._request)
    out = gcp.issue_competition_check("gitlab-org/gitlab", 99, author_username="rafagye")
    assert out["ok"] is True
    assert out["safe_to_claim"] is True