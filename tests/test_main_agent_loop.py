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


def test_main_agent_loop_maintains_separate_user_and_codex_histories(monkeypatch) -> None:
    user_session = SessionManager(max_messages=4)
    codex_session = SessionManager(max_messages=4)

    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "response": SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ignored"))]),
            "text": "MAIN::task",
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        session_manager=user_session,
        codex_session_manager=codex_session,
        session_limit=5,
        codex_session_limit=5,
    )

    loop.explain_user_message(user_message="raw task", goal="goal")
    loop.record_codex_exchange(
        codex_task="MAIN::task",
        codex_result={"final_message": "codex output", "stderr": ""},
    )

    assert loop.get_user_history() == [
        {"role": "user", "content": '{"goal": "goal", "user_message": "raw task"}'},
        {"role": "assistant", "content": "MAIN::task"},
    ]
    assert loop.get_codex_history() == [
        {"role": "user", "content": "MAIN::task"},
        {"role": "assistant", "content": "codex output"},
    ]


def test_main_agent_loop_reset_round_state_clears_histories() -> None:
    user_session = SessionManager(max_messages=4)
    codex_session = SessionManager(max_messages=4)
    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        session_manager=user_session,
        codex_session_manager=codex_session,
    )

    loop.goal = "goal"
    loop.current_message = "task"
    user_session.add_message(role="user", content="u")
    codex_session.add_message(role="assistant", content="a")

    loop.reset_round_state()

    assert loop.goal == ""
    assert loop.current_message == ""
    assert loop.get_user_history() == []
    assert loop.get_codex_history() == []
