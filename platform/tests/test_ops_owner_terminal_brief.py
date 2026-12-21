from __future__ import annotations

import sys
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from inneros_core_runtime import ops_owner_terminal_brief as otb


def test_classify_owner_action_from_human_field():
    task = {
        "status": "blocked",
        "evidence": {"owner_human_action_required": "Crear rol IAM InnerOSMSPLabConsumerRole"},
    }
    assert otb.classify_terminal(task) == "owner_action_required"
    assert otb.lifecycle_event_key(task) == "blocked_owner_action"


def test_classify_pipeline_from_pytest_stderr():
    task = {
        "status": "failed",
        "evidence": {
            "agent_result": {
                "test_results": {"stderr": "ERROR: file or directory not found: tests/foo.py"},
                "notes": "bounded_run_failed",
            }
        },
    }
    assert otb.classify_terminal(task) == "pipeline_retry"
    assert otb.lifecycle_event_key(task) == "failed_pipeline"


def test_terminal_block_contains_next_step():
    task = {
        "status": "blocked",
        "task_id": "ops_x",
        "evidence": {"owner_human_action_required": "aws login en AMD"},
    }
    block = otb.terminal_detail_block(task)
    assert "Siguiente paso" in block
    assert "owner_action" in block or "acción tuya" in block