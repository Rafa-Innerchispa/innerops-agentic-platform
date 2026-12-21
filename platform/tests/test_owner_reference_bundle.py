from inneros_core_runtime import human_task_id as hti


def test_owner_reference_links_msg_and_ops() -> None:
    task = {
        "task_id": "ops_abc123def456",
        "human_task_id": "MEDIA-INNERCHISPA",
        "correlation_id": "MEDIA-INNERCHISPA-10MIN-20261130",
        "source_message_id": "msg_6e4e57552066f24a",
        "title": "Video 10 min",
    }
    refs = hti.owner_reference_bundle(task)
    assert refs["task_id"] == "ops_abc123def456"
    assert refs["source_message_id"] == "msg_6e4e57552066f24a"
    assert "ops_abc123def456" in refs["line"]
    assert "msg_6e4e57552066f24a" in refs["line"]
    assert refs["short_line"].startswith("MEDIA-INNERCHISPA")
    assert refs["pocket_line"] == "msg_6e4e57552066f24a ↔ ops_abc123def456"


def test_owner_reference_without_message() -> None:
    task = {"task_id": "ops_deadbeef", "correlation_id": "ops_deadbeef", "title": "Fix CI"}
    refs = hti.owner_reference_bundle(task)
    assert refs["line"].endswith("ops_deadbeef")
    assert refs.get("source_message_id") == ""