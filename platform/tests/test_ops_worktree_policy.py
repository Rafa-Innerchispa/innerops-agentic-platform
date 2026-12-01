"""Política de worktree/repo — títulos [Competencia/…], repo_optional, slugs falsos."""

from __future__ import annotations

from inneros_core_runtime import ops_worktree_policy as owp


def test_lane_title_not_treated_as_repo() -> None:
    title = "[Competencia/Externo/ANTIGRAVITY] E2E Dot"
    assert owp.title_is_lane_metadata(title) is True
    task = {
        "title": title,
        "objective": title,
        "payload": {"repo_optional": True, "target_execution_node": "amd"},
    }
    assert owp.worktree_explicitly_optional(task) is True
    assert owp.resolve_worktree_repo(task, inferred="Competencia/Externo") == ""


def test_false_owner_slug_rejected() -> None:
    assert owp.is_false_repo_slug("competencia/externo") is True
    assert owp.is_false_repo_slug("ralfia/innerops-agentic-platform") is False


def test_explicit_real_repo_with_optional_false_still_worktrees() -> None:
    task = {
        "title": "Fix CI",
        "repo": "ralfia/innerops-agentic-platform",
        "payload": {"repo_optional": False},
    }
    assert owp.worktree_explicitly_optional(task) is False
    assert (
        owp.resolve_worktree_repo(task, inferred="")
        == "ralfia/innerops-agentic-platform"
    )


def test_sanitize_clears_false_persisted_repo() -> None:
    task = {
        "title": "[Fleet/Canary] matrix",
        "repo": "Fleet/Canary",
        "payload": {"repo_optional": True},
    }
    assert owp.sanitize_repo_field(task) is None


def test_github_url_inference_still_works_when_required() -> None:
    task = {
        "title": "PR en github.com/ralfia/foo",
        "payload": {},
    }
    assert owp.worktree_explicitly_optional(task) is False
    assert owp.resolve_worktree_repo(task, inferred="ralfia/foo") == "ralfia/foo"