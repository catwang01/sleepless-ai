from __future__ import annotations

from types import SimpleNamespace

from sla.domain.main_agent_loop import MainAgentLoop
from sla.infrastructure.session_manager import SessionManager
import sla.domain.main_agent_loop as main_agent_loop_module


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

    assert result.startswith("Execution Spec\n")
    assert "Goal: goal" in result
    assert "Task: MAIN::rewritten" in result
    assert "Acceptance Criteria:" in result
    assert loop.goal == "goal"
    assert loop.current_message == result
    assert session.get_recent(2) == [
        {"role": "user", "content": '{"goal": "goal", "user_message": "raw task"}'},
        {"role": "assistant", "content": result},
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
        {
            "role": "assistant",
            "content": (
                "Execution Spec\n"
                "Goal: goal\n"
                "Task: MAIN::task\n"
                "Task Source:\n"
                "- Derive tasks from the user's core goal by decomposing it into concrete, necessary, and deliverable steps.\n"
                "- Add practical follow-up work based on best practices when it materially improves the requested outcome.\n"
                "- Keep boundaries modular and dependency-aware so each task has a clear, single responsibility.\n"
                "- Define explicit acceptance criteria and validation methods for each task.\n"
                "Constraints:\n"
                "- Preserve explicit user constraints and existing project conventions.\n"
                "- If details are missing, proceed with the safest minimal assumption and record it.\n"
                "Acceptance Criteria:\n"
                "- Implement the requested behavior end-to-end.\n"
                "- Add or update automated tests for changed behavior.\n"
                "- Run relevant validation commands and report outcomes.\n"
                "Final Response Format:\n"
                "- Summary of what was changed\n"
                "- Files changed\n"
                "- Tests and command results\n"
                "- Remaining risks or follow-up work"
            ),
        },
    ]
    assert loop.get_codex_history() == [
        {"role": "user", "content": "MAIN::task"},
        {"role": "assistant", "content": "codex output"},
    ]


def test_main_agent_loop_evaluate_next_step_uses_internal_judge() -> None:
    captured: dict[str, object] = {}

    def _fake_judge_next_step(**kwargs):  # noqa: ANN003
        captured.update(kwargs)
        return {"done": True, "next_task": "", "reason": "ok", "user_prompt": "reply user"}

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        judge_model="judge-model",
        judge_next_step=_fake_judge_next_step,
    )

    decision = loop.evaluate_next_step(
        goal="goal",
        last_task="task",
        codex_result={"returncode": 0, "final_message": "ok", "stderr": ""},
    )

    assert decision["done"] is True
    assert captured["judge_model"] == "judge-model"
    assert captured["goal"] == "goal"
    assert isinstance(captured["session_manager"], SessionManager)
