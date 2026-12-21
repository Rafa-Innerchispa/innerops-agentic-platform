from inneros_core_runtime import ops_owner_auth_policy as p


def test_cursor_canary_requires_pwa() -> None:
    task = {
        "from_agent": "cursor_seq_echo_canary",
        "owner_execution_summary": {"requires_owner_authorization": True},
    }
    assert p.blocks_autopilot_trust(task) is True


def test_fleet_canary_may_autopilot() -> None:
    task = {"from_agent": "inneros_fleet_canary_matrix", "payload": {}}
    assert p.blocks_autopilot_trust(task) is False


def test_antigravity_assignee_requires_pwa() -> None:
    task = {"assignee": "antigravity", "from_agent": "inneros_node_e2e", "payload": {}}
    assert p.requires_owner_pwa_authorization(task) is True


def test_media_correlation_requires_pwa() -> None:
    task = {"correlation_id": "MEDIA-INNERCHISPA-10MIN-20261130", "payload": {}}
    assert p.blocks_autopilot_trust(task) is True