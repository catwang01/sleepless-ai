from __future__ import annotations

from sla.presentation import TuiConversationRenderer, WebConversationRenderer, build_conversation_view


def test_build_conversation_view_normalizes_round_messages() -> None:
    view = build_conversation_view(
        created_at="2026-03-21T00:00:00+00:00",
        repo_path="/tmp/repo",
        goal="ship feature",
        status="done",
        max_rounds=3,
        codex_token_usage_total={"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
        rounds=[
            {
                "round": 1,
                "codex_returncode": 0,
                "messages": [
                    {"role": "user", "content": "task", "timestamp": "2026-03-21T01:00:00+00:00"},
                    {"role": "codex", "content": "done"},
                ],
            }
        ],
    )

    assert view.goal == "ship feature"
    assert len(view.rounds) == 1
    assert view.rounds[0].messages[0].timestamp == "2026-03-21T01:00:00+00:00"
    assert view.rounds[0].messages[1].role == "codex"


def test_build_conversation_view_falls_back_when_messages_missing() -> None:
    view = build_conversation_view(
        created_at="2026-03-21T00:00:00+00:00",
        repo_path="/tmp/repo",
        goal="ship feature",
        status="running",
        max_rounds=3,
        codex_token_usage_total={},
        rounds=[
            {
                "round": 2,
                "task": "write tests",
                "codex_final_message": "done",
                "judge_decision": {"done": False, "next_task": "continue"},
            }
        ],
    )

    assert [message.role for message in view.rounds[0].messages] == ["user", "main agent", "main agent"]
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
