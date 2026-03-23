from __future__ import annotations

from types import SimpleNamespace

from sla.domain.main_agent_loop import AgentLoopRunner, AgentLoopRunnerCallbacks, MainAgentLoop
from sla.infrastructure.session_manager import SessionManager
import sla.domain.main_agent_loop as main_agent_loop_module


def test_main_agent_loop_explain_user_message_tracks_goal_and_current_message(monkeypatch) -> None:
    session = SessionManager(max_messages=4)

    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "response": SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ignored"))]),
            "thinking": "x",
            "text": '{"route":"sub_agent","content":"MAIN::rewritten","metadata":{"intent":"code_execution","confidence":0.9,"requires_confirmation":false}}',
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
            "text": '{"route":"sub_agent","content":"MAIN::task","metadata":{"intent":"code_execution","confidence":0.9,"requires_confirmation":false}}',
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


def test_main_agent_loop_explain_user_message_extracts_to_sub_agent_json(monkeypatch) -> None:
    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "response": SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"route":"sub_agent","content":"Implement endpoint and add tests","metadata":{"intent":"code_execution","confidence":0.9,"requires_confirmation":false}}'
                        )
                    )
                ]
            )
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
    )

    result = loop.explain_user_message(user_message="raw task", goal="goal")

    assert result == "Implement endpoint and add tests"


def test_main_agent_loop_explain_user_message_extracts_to_user_json(monkeypatch) -> None:
    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "response": SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"route":"user","content":"Please clarify the target branch","metadata":{"intent":"information_query","confidence":0.9,"requires_confirmation":false}}'
                        )
                    )
                ]
            )
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
    )

    result = loop.explain_user_message(user_message="raw task", goal="goal")

    assert result == "Please clarify the target branch"


def test_main_agent_loop_keeps_backward_compatibility_for_old_schema(monkeypatch) -> None:
    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "response": SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"to_user": "", "to_sub_agent": "Implement endpoint and add tests"}'
                        )
                    )
                ]
            )
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
    )

    plan = loop.explain_user_message_plan(user_message="raw task", goal="goal")

    assert plan["route"] == "sub_agent"
    assert plan["content"] == "Implement endpoint and add tests"


def test_agent_loop_runner_extract_next_message_prefers_next_message() -> None:
    decision = {
        "next_message": "  keep going with tests  ",
        "next_task": "fallback task",
    }

    assert AgentLoopRunner._extract_next_message(decision) == "keep going with tests"


def test_agent_loop_runner_extract_next_message_falls_back_to_next_task() -> None:
    decision = {
        "next_message": "   ",
        "next_task": "  fix lint and rerun  ",
    }

    assert AgentLoopRunner._extract_next_message(decision) == "fix lint and rerun"


def test_agent_loop_runner_emit_codex_result_events_emits_final_or_stderr() -> None:
    events: list[tuple[str, dict[str, object]]] = []

    runner = AgentLoopRunner(
        main_agent_loop=SimpleNamespace(runtime_config=SimpleNamespace()),
        queues=SimpleNamespace(),
        port=AgentLoopRunnerCallbacks(
            request_input=lambda kind: None,
            emit_event=lambda event, payload: events.append((event, payload)),
            run_codex_exec=lambda **kwargs: {},
            merge_codex_worktree=lambda **kwargs: {},
            freeze_activity_summary=lambda value: value,
            new_activity_summary=lambda: {},
            format_activity_summary=lambda value: str(value),
            format_token_usage=lambda value: str(value),
            build_round_messages=lambda message, codex_result, decision: [],
            resolve_conversation_log_path=lambda **kwargs: "",
            write_conversation_log=lambda *args, **kwargs: None,
            append_prompt_history=lambda *args, **kwargs: None,
            task_cancelled_history_entry="cancelled",
        ),
    )

    runner._emit_codex_result_events(
        round_number=1,
        codex_result={"returncode": 0, "final_message": "done", "stderr": ""},
    )
    runner._emit_codex_result_events(
        round_number=2,
        codex_result={"returncode": 1, "final_message": "", "stderr": "line1\nline2"},
    )

    assert events == [
        ("round_codex_returncode", {"round": 1, "returncode": 0}),
        ("round_codex_final", {"round": 1, "final": "done"}),
        ("round_codex_returncode", {"round": 2, "returncode": 1}),
        ("round_codex_stderr_tail", {"round": 2, "stderr_tail": "line1\nline2"}),
    ]
