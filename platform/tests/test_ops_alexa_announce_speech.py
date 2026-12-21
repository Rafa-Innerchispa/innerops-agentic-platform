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
    assert "operation ending" in phrase.lower() or "terminación" in phrase.lower()
    assert "a b c d e f 1 2" in phrase or "abcdef12" in phrase.replace(" ", "")
    assert "canary" in phrase.lower() or "codex" in phrase.lower()
    assert "la tarea" not in phrase.lower()