from __future__ import annotations

from sla.presentation.conversation import build_conversation_view
from sla.presentation.renderers import TuiConversationRenderer, WebConversationRenderer
from sla.presentation.tui.viewer import _rounds_from_payload, _rounds_from_session_entries


def test_rounds_from_session_entries_extracts_round_messages() -> None:
    rounds = _rounds_from_session_entries(
        [
            {
                "role": "subagent",
                "content": "done",
                "system_state": {
                    "phase": "subagent_message",
                    "round": 1,
                    "codex_returncode": 0,
                },
                "nested_dialogues": [
                    {"role": "user", "content": "task", "timestamp": "2026-03-21T01:00:00+00:00"},
                    {"role": "codex", "content": "done"},
                ],
            }
        ]
    )

    assert rounds[0]["round"] == 1
    assert rounds[0]["messages"][0]["timestamp"] == "2026-03-21T01:00:00+00:00"
    assert rounds[0]["messages"][1]["role"] == "codex"


def test_build_conversation_view_from_session_entries_rounds() -> None:
    rounds = _rounds_from_session_entries(
        [
            {
                "role": "subagent",
                "content": "done",
                "system_state": {
                    "phase": "subagent_message",
                    "round": 2,
                    "codex_returncode": 0,
                },
                "nested_dialogues": [
                    {"role": "user", "content": "write tests"},
                    {"role": "main agent", "content": "done"},
                ],
            }
        ]
    )

    view = build_conversation_view(
        created_at="2026-03-21T00:00:00+00:00",
        repo_path="/tmp/repo",
        goal="ship feature",
        status="running",
        max_rounds=3,
        codex_token_usage_total={},
        rounds=rounds,
    )

    assert view.goal == "ship feature"
    assert len(view.rounds) == 1
    assert [message.role for message in view.rounds[0].messages] == ["user", "main agent"]
    assert view.rounds[0].messages[0].content == "write tests"


def test_web_and_tui_renderers_share_same_view() -> None:
    view = build_conversation_view(
        created_at="2026-03-21T00:00:00+00:00",
        repo_path="/tmp/repo",
        goal="ship feature",
        status="done",
        codex_session_id="sess_codex_001",
        sla_session_id="sla_001",
        max_rounds=3,
        codex_token_usage_total={},
        rounds=[{"round": 1, "codex_returncode": 0, "messages": [{"role": "user", "content": "task"}]}],
    )

    web_payload = WebConversationRenderer().render(view)
    tui_text = TuiConversationRenderer().render(view)

    assert web_payload["goal"] == "ship feature"
    assert web_payload["codex_session_id"] == "sess_codex_001"
    assert web_payload["sla_session_id"] == "sla_001"
    assert web_payload["rounds"][0]["messages"][0]["content"] == "task"
    assert "Goal: ship feature" in tui_text
    assert "Codex Session: sess_codex_001" in tui_text
    assert "SLA Session: sla_001" in tui_text
    assert "[Round 1] codex rc=0" in tui_text


def test_rounds_from_payload_prefers_top_level_rounds() -> None:
    rounds = _rounds_from_payload(
        {
            "rounds": [
                {
                    "round": 1,
                    "codex_returncode": 0,
                    "messages": [{"role": "user", "content": "task-1"}],
                }
            ],
            "session": {
                "entries": [
                    {
                        "role": "subagent",
                        "system_state": {"phase": "subagent_message", "round": 2, "codex_returncode": 1},
                        "nested_dialogues": [{"role": "user", "content": "legacy"}],
                    }
                ]
            },
        }
    )

    assert len(rounds) == 1
    assert rounds[0]["round"] == 1
    assert rounds[0]["messages"][0]["content"] == "task-1"


def test_rounds_from_payload_falls_back_to_session_entries() -> None:
    rounds = _rounds_from_payload(
        {
            "session": {
                "entries": [
                    {
                        "role": "subagent",
                        "system_state": {"phase": "subagent_message", "round": 3, "codex_returncode": 0},
                        "nested_dialogues": [{"role": "user", "content": "task-legacy"}],
                    }
                ]
            }
        }
    )

    assert len(rounds) == 1
    assert rounds[0]["round"] == 3
    assert rounds[0]["messages"][0]["content"] == "task-legacy"
