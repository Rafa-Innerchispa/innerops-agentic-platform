from __future__ import annotations

from inneros_core_runtime.notifications import ops_alexa_announce as ax


def test_format_spoken_includes_ops_suffix_and_title():
    task = {
        "task_id": "ops_abcdef123456",
        "human_task_id": "MATRIX-CODEX-01",
        "title": "[matrix40r/intel/ext] codex synthetic canary slot=3",
        "assignee": "codex",
        "objective": "Editar docs/CODEX_CANARY.md",
    }
    phrase = ax.format_spoken(task, event="completed")
    assert "tarea finalizada" in phrase.lower()
    assert "canary" in phrase.lower() or "codex" in phrase.lower()


def test_format_spoken_authorized_spanish_lead():
    task = {"task_id": "ops_abc123", "title": "Prueba", "assignee": "cursor"}
    phrase = ax.format_spoken(task, event="authorized")
    assert "tarea aprobada" in phrase.lower()