from __future__ import annotations

from types import SimpleNamespace

from sla.domain.agent_render_queue import RenderToAgentEventType
from sla.domain.main_agent_loop import AgentLoopRunner, AgentLoopRunnerCallbacks, MainAgentLoop
from sla.infrastructure.session_manager import SessionManager
import sla.domain.main_agent_loop as main_agent_loop_module


def test_main_agent_loop_explain_user_message_plan_tracks_goal_and_current_message(monkeypatch) -> None:
    session = SessionManager(max_messages=4)

    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "thinking": "x",
            "data": {"to": "subagent", "message": "MAIN::rewritten"},
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        session_manager=session,
        session_limit=5,
    )

    result = loop.explain_user_message_plan(user_message="raw task", goal="goal")

    assert result["message"] == "MAIN::rewritten"
    assert loop.goal == "goal"
    assert loop.current_message == "MAIN::rewritten"
    assert session.get_recent(2) == []


def test_main_agent_loop_builds_messages_with_agents_system_prompt_and_main_system_prompt_last(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        captured.update(kwargs)
        return {
            "data": {"to": "subagent", "message": "MAIN::rewritten"},
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="main prompt: {user_input}",
        agents_system_prompt="agents prompt",
        session_limit=5,
    )

    loop.user_session_manager.add_messages(
        [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
        ]
    )
    loop.explain_user_message_plan(user_message="raw task", goal="goal")

    sent_messages = captured["messages"]
    assert isinstance(sent_messages, list)
    assert sent_messages[0] == {"role": "system", "content": "agents prompt"}
    assert sent_messages[1] == {"role": "user", "content": "u1"}
    assert sent_messages[2] == {"role": "assistant", "content": "a1"}
    assert sent_messages[3] == {"role": "user", "content": "raw task"}
    assert sent_messages[4] == {"role": "assistant", "content": "main prompt: raw task"}


def test_main_agent_loop_maintains_separate_user_and_codex_histories(monkeypatch) -> None:
    user_session = SessionManager(max_messages=4)
    codex_session = SessionManager(max_messages=4)

    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "data": {"to": "subagent", "message": "MAIN::task"},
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

    loop.explain_user_message_plan(user_message="raw task", goal="goal")
    loop.record_codex_exchange(
        codex_task="MAIN::task",
        codex_result={"final_message": "codex output", "stderr": ""},
    )

    assert loop.get_user_history() == []
    assert loop.get_codex_history() == [
        {"role": "user", "content": "MAIN::task"},
        {"role": "assistant", "content": "codex output"},
    ]


def test_main_agent_loop_record_codex_exchange_deduplicates_existing_subagent_instruction() -> None:
    codex_session = SessionManager(max_messages=4)
    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        codex_session_manager=codex_session,
        codex_session_limit=5,
    )

    loop.record_subagent_instruction("fix flaky test")
    loop.record_codex_exchange(
        codex_task="fix flaky test",
        codex_result={"final_message": "done", "stderr": ""},
    )

    assert loop.get_codex_history() == [
        {"role": "user", "content": "fix flaky test"},
        {"role": "assistant", "content": "done"},
    ]


def test_main_agent_loop_record_user_visible_message_adds_assistant_history() -> None:
    session = SessionManager(max_messages=4)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        session_manager=session,
    )

    loop.record_user_visible_message("  hello user  ")
    loop.record_user_visible_message("   ")

    assert session.get_recent(2) == [{"role": "assistant", "content": "hello user"}]


def test_agent_loop_runner_record_judge_user_prompt_for_user_routes_to_main_agent_history() -> None:
    seen: list[str] = []

    runner = AgentLoopRunner(
        main_agent_loop=SimpleNamespace(
            runtime_config=SimpleNamespace(),
            record_user_visible_message=lambda message: seen.append(message),
        ),
        queues=SimpleNamespace(),
        port=AgentLoopRunnerCallbacks(
            request_input=lambda kind: None,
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

    runner._record_judge_user_prompt_for_user("  judge->user text  ")
    runner._record_judge_user_prompt_for_user("   ")

    assert seen == ["judge->user text"]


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
    assert captured["user_history"] == []


def test_main_agent_loop_evaluate_next_step_forwards_user_history() -> None:
    captured: dict[str, object] = {}

    def _fake_judge_next_step(**kwargs):  # noqa: ANN003
        captured.update(kwargs)
        return {"done": False, "next_task": "continue", "reason": "ok", "user_prompt": "continue"}

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        judge_model="judge-model",
        judge_next_step=_fake_judge_next_step,
    )

    loop.user_session_manager.add_messages(
        [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
        ]
    )
    loop.evaluate_next_step(
        goal="goal",
        last_task="task",
        codex_result={"returncode": 0, "final_message": "ok", "stderr": ""},
    )

    assert captured["user_history"] == [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
    ]


def test_main_agent_loop_evaluate_next_step_forwards_agents_system_prompt() -> None:
    captured: dict[str, object] = {}

    def _fake_judge_next_step(**kwargs):  # noqa: ANN003
        captured.update(kwargs)
        return {"done": False, "next_task": "continue", "reason": "ok", "user_prompt": "continue"}

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
        agents_system_prompt="agents prompt",
        judge_model="judge-model",
        judge_next_step=_fake_judge_next_step,
    )

    loop.evaluate_next_step(
        goal="goal",
        last_task="task",
        codex_result={"returncode": 0, "final_message": "ok", "stderr": ""},
    )

    assert captured["agents_system_prompt"] == "agents prompt"


def test_main_agent_loop_explain_user_message_plan_extracts_to_subagent_json(monkeypatch) -> None:
    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "data": {"to": "subagent", "message": "Implement endpoint and add tests"}
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
    )

    result = loop.explain_user_message_plan(user_message="raw task", goal="goal")

    assert result["message"] == "Implement endpoint and add tests"


def test_main_agent_loop_explain_user_message_plan_extracts_to_user_json(monkeypatch) -> None:
    def _fake_chat_with_json_extraction(**kwargs):  # noqa: ANN003
        del kwargs
        return {
            "data": {"to": "user", "message": "Please clarify the target branch"}
        }

    monkeypatch.setattr(main_agent_loop_module, "chat_with_json_extraction", _fake_chat_with_json_extraction)

    loop = MainAgentLoop(
        client=object(),
        manager_model="gpt-5.4-mini",
        system_prompt="system prompt",
    )

    result = loop.explain_user_message_plan(user_message="raw task", goal="goal")

    assert result["message"] == "Please clarify the target branch"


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


def test_agent_loop_runner_resolve_plan_message_validates_to_type() -> None:
    runner = AgentLoopRunner(
        main_agent_loop=SimpleNamespace(
            runtime_config=SimpleNamespace(),
            explain_user_message_plan=lambda **_kwargs: {"to": True, "message": "task"},
        ),
        queues=SimpleNamespace(),
        port=AgentLoopRunnerCallbacks(
            request_input=lambda kind: None,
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

    route_value, current_message = runner._resolve_plan_message(user_message="hello", goal="goal")

    assert route_value == "user"
    assert current_message == "task"


def test_agent_loop_runner_emit_routed_message_records_subagent_instruction() -> None:
    seen: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []

    runner = AgentLoopRunner(
        main_agent_loop=SimpleNamespace(
            runtime_config=SimpleNamespace(),
            record_subagent_instruction=lambda message: seen.append(message),
        ),
        queues=SimpleNamespace(),
        port=AgentLoopRunnerCallbacks(
            request_input=lambda kind: None,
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
    runner.queues.emit_event = lambda event, payload=None, channel="stdout": events.append((event, payload or {}))

    routed_to_user = runner._emit_routed_message(route_value="user", message="hello user")
    routed_to_subagent = runner._emit_routed_message(route_value="subagent", message="fix tests")

    assert routed_to_user is True
    assert routed_to_subagent is False
    assert seen == ["fix tests"]
    assert events == [
        ("plain_text", {"text": "main agent> hello user"}),
        ("main_agent_message", {"message": "fix tests"}),
    ]


def test_agent_loop_runner_emit_codex_result_events_emits_final_or_stderr() -> None:
    events: list[tuple[str, dict[str, object]]] = []

    runner = AgentLoopRunner(
        main_agent_loop=SimpleNamespace(runtime_config=SimpleNamespace()),
        queues=SimpleNamespace(),
        port=AgentLoopRunnerCallbacks(
            request_input=lambda kind: None,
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
    runner.queues.emit_event = lambda event, payload=None, channel="stdout": events.append((event, payload or {}))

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


def _build_runner_for_push_input_test(push_event) -> AgentLoopRunner:
    return AgentLoopRunner(
        main_agent_loop=SimpleNamespace(runtime_config=SimpleNamespace()),
        queues=SimpleNamespace(push=push_event),
        port=AgentLoopRunnerCallbacks(
            request_input=lambda kind: None,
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


def test_agent_loop_runner_push_render_input_treats_merge_with_ascii_semicolon_as_merge() -> None:
    pushed: list[object] = []
    runner = _build_runner_for_push_input_test(lambda event: pushed.append(event))

    runner._push_render_input("/merge;")

    assert pushed
    assert pushed[0].type == RenderToAgentEventType.MERGE


def test_agent_loop_runner_push_render_input_treats_merge_with_fullwidth_semicolon_as_merge() -> None:
    pushed: list[object] = []
    runner = _build_runner_for_push_input_test(lambda event: pushed.append(event))

    runner._push_render_input("/merge；")

    assert pushed
    assert pushed[0].type == RenderToAgentEventType.MERGE
