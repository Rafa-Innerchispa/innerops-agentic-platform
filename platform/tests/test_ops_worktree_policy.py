"""Política de worktree/repo — matrices de fallos históricos Dot/NL ops."""

from __future__ import annotations

import pytest

from inneros_core_runtime import ops_worktree_policy as owp


@pytest.mark.parametrize(
    "title",
    [
        "[Competencia/Externo/ANTIGRAVITY] E2E",
        "[Home/Owner/PWA] pedir",
        "[Fleet/Canary] matrix",
        "[Dot/NL] sin repo",
        "[Carril/Correo] ops",
    ],
)
def test_bracket_lane_never_worktrees_from_title_infer(title: str) -> None:
    task = {"title": title, "objective": title, "payload": {"repo_optional": True}}
    assert owp.title_is_lane_metadata(title) is True
    assert owp.resolve_worktree_repo(task, inferred="Competencia/Externo") == ""


@pytest.mark.parametrize(
    "slug,expected_false",
    [
        ("competencia/externo", True),
        ("Competencia/Externo", True),
        ("fleet/canary", True),
        ("home/owner", True),
        ("dot/nl", True),
        ("Rafa-Innerchispa/innerops-agentic-platform", False),
        ("ralfia/foo", False),
        ("singlesegment", False),
    ],
)
def test_false_slug_matrix(slug: str, expected_false: bool) -> None:
    assert owp.is_false_repo_slug(slug) is expected_false


@pytest.mark.parametrize(
    "payload,title,expect_optional",
    [
        ({"repo_optional": True}, "x", True),
        ({"worktree_required": False}, "x", True),
        ({"worktree_required": "false"}, "x", True),
        ({"repo_optional": False, "canonical_repo": "org/repo"}, "Fix", False),
        ({}, "[Home/X]", True),
        ({}, "normal task", False),
    ],
)
def test_optional_flags(payload: dict, title: str, expect_optional: bool) -> None:
    task = {"title": title, "payload": payload, "task_class": "operational"}
    assert owp.worktree_explicitly_optional(task) is expect_optional


def test_operational_without_repo_skips_worktree() -> None:
    task = {"task_class": "operational", "title": "NL", "payload": {}}
    assert owp.worktree_explicitly_optional(task) is True
    assert owp.resolve_worktree_repo(task, inferred="fleet/canary") == ""


def test_operational_with_real_repo_keeps_worktree() -> None:
    task = {
        "task_class": "operational",
        "title": "NL",
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "payload": {"repo_optional": False},
    }
    assert owp.resolve_worktree_repo(task, inferred="") == "Rafa-Innerchispa/innerops-agentic-platform"


def test_sanitize_strips_false_repo_at_claim() -> None:
    task = {
        "title": "[Competencia/Externo/CURSOR]",
        "repo": "Competencia/Externo",
        "payload": {"repo_optional": True},
    }
    assert owp.sanitize_repo_field(task) is None


def test_github_inference_when_coding_task() -> None:
    task = {"title": "ver github.com/Rafa-Innerchispa/foo", "payload": {}}
    assert owp.resolve_worktree_repo(task, inferred="Rafa-Innerchispa/foo") == "Rafa-Innerchispa/foo"