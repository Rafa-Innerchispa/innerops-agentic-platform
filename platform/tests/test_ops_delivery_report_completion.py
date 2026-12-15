"""Delivery reports must be closable; coding tasks must still prove a commit.

A report attests to work done elsewhere and never produces a commit of its own.
Requiring one stranded those tasks in awaiting_*_claim forever.
"""
from __future__ import annotations

from inneros_core_runtime import ops_completion_policy as ocp


def test_informational_report_never_requires_commit():
    task = {
        "task_id": "ops_x",
        "task_class": "coding",
        "title": "PASS e2e — entrega técnica cerrada",
        "repo": "Rafa-Innerchispa/innerops-agentic-platform",
        "payload": {"informational_only": True, "status": "PASS"},
    }
    assert ocp.is_delivery_report(task) is True
    assert ocp.requires_git_commit(task) is False


def test_technical_report_envelope_is_a_report():
    task = {
        "task_id": "ops_y",
        "task_class": "coding",
        "title": "InnerSpark desplegado",
        "repo": "a/b",
        "payload": {"technical_report": {"event_origin": "agent_technical_status"}},
    }
    assert ocp.is_delivery_report(task) is True
    assert ocp.requires_git_commit(task) is False


def test_terminal_payload_status_is_a_report():
    task = {
        "task_id": "ops_z",
        "task_class": "coding",
        "title": "delivery",
        "repo": "a/b",
        "payload": {"status": "PASS"},
    }
    assert ocp.is_delivery_report(task) is True
    assert ocp.requires_git_commit(task) is False


def test_explicit_report_task_class():
    task = {"task_id": "ops_r", "task_class": "delivery_report", "repo": "a/b"}
    assert ocp.is_delivery_report(task) is True
    assert ocp.requires_git_commit(task) is False


def test_coding_task_still_requires_commit():
    """The exemption must not weaken the gate for real work."""
    task = {"task_id": "ops_c", "task_class": "coding", "title": "implement feature", "repo": "a/b"}
    assert ocp.is_delivery_report(task) is False
    assert ocp.requires_git_commit(task) is True


def test_coding_task_with_commit_wording_still_requires_commit():
    task = {
        "task_id": "ops_d",
        "task_class": "coding",
        "title": "fix and open PR",
        "repo": "a/b",
        "payload": {"prompt": "implement and commit the change"},
    }
    assert ocp.is_delivery_report(task) is False
    assert ocp.requires_git_commit(task) is True


def test_report_without_payload_is_not_assumed_to_be_report():
    task = {"task_id": "ops_e", "task_class": "coding", "title": "work", "repo": "a/b"}
    assert ocp.is_delivery_report(task) is False
    assert ocp.requires_git_commit(task) is True
