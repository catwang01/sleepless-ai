from __future__ import annotations

from types import SimpleNamespace

from sla.services import MainAgentLoop, SessionManager
from sla.services import main_agent_loop as main_agent_loop_module


def test_main_agent_loop_explain_user_message_tracks_goal_and_current_message(monkeypatch) -> None:
    session = SessionManager(max_messages=4)

    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "response": SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ignored"))]),
            "thinking": "x",
            "text": "MAIN::rewritten",
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        session_manager=session,
        session_limit=5,
    )

    result = loop.explain_user_message(user_message="raw task", goal="goal")

    assert result == "MAIN::rewritten"
    assert loop.goal == "goal"
    assert loop.current_message == "MAIN::rewritten"
    assert session.get_recent(2) == [
        {"role": "user", "content": '{"goal": "goal", "user_message": "raw task"}'},
        {"role": "assistant", "content": "MAIN::rewritten"},
    ]
