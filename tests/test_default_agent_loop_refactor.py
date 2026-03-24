from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

from sla.domain.entities.session import Session
from sla.services.default_agent_loop import (
    DefaultAgentLoop,
    DefaultAgentLoopRuntimeContext,
    DefaultAgentLoopState,
)
from sla.services.in_memory_agent_render_queue import InMemoryAgentRenderQueue


class _SpyQueue:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []

    def emit_event(self, event: str, payload: dict[str, str]) -> None:
        self.calls.append((event, payload))


class _FakeSessionRepository:
    def __init__(self) -> None:
        self.saved: Session | None = None

    def load(self, session_id: str) -> Session | None:  # noqa: ARG002
        return None

    def save(self, session: Session) -> None:
        self.saved = session


def _build_loop(*, session_repository_factory):
    return DefaultAgentLoop(
        load_supervisor_config=lambda *_args, **_kwargs: object(),
        openai_client_factory=lambda **_kwargs: object(),
        resolve_resume_session_id=lambda _resume: None,
        resolve_resume_worktree_session=lambda _resume: None,
        session_repository_factory=session_repository_factory,
        prompt_task=lambda: "task",
        run_codex_exec=lambda **_kwargs: {},
        merge_codex_worktree=lambda **_kwargs: {},
        freeze_activity_summary=lambda summary: summary,
        new_activity_summary=lambda: {},
        format_activity_summary=lambda _summary: "",
        format_token_usage=lambda _usage: "",
        main_agent_system_prompt="system",
        judge_next_step=lambda **_kwargs: {},
        build_round_messages=lambda **_kwargs: [],
        prompt_next_task_after_done=lambda: None,
        resolve_conversation_log_path=lambda *_args, **_kwargs: Path("conversation.json"),
        write_conversation_log=lambda **_kwargs: None,
        serve_conversation_ui=lambda **_kwargs: None,
        append_prompt_history=lambda _entry: None,
        set_prompt_statusline=lambda _text: None,
        clear_prompt_statusline=lambda: None,
        task_cancelled_history_entry="cancelled",
    )


def test_handle_errors_emits_plain_text_and_returns_failure_code() -> None:
    loop = _build_loop(session_repository_factory=lambda _path: _FakeSessionRepository())
    queue = _SpyQueue()

    code = loop._handle_errors(queues=queue, message="boom")

    assert code == 2
    assert queue.calls == [("plain_text", {"text": "boom"})]


def test_prepare_prompt_returns_error_when_api_key_missing(monkeypatch, tmp_path: Path) -> None:
    loop = _build_loop(session_repository_factory=lambda _path: _FakeSessionRepository())
    runtime = SimpleNamespace(
        notifications_enabled=False,
        repo_path=tmp_path,
        api_key=None,
        resume=None,
        task="ship feature",
    )
    monkeypatch.setattr(
        "sla.services.default_agent_loop.RuntimeConfig.from_config_and_args",
        staticmethod(lambda config, args: runtime),
    )

    context, state, error_code = loop._prepare_prompt(args=argparse.Namespace(config=None))

    assert context is None
    assert state is None
    assert error_code == 2


def test_process_response_persists_session_and_returns_exit_code(capsys, tmp_path: Path) -> None:
    repository = _FakeSessionRepository()
    loop = _build_loop(session_repository_factory=lambda _path: repository)
    context = DefaultAgentLoopRuntimeContext.model_construct(
        queues=InMemoryAgentRenderQueue(),
        runtime=SimpleNamespace(
            repo_path=tmp_path,
            config_path="config.yml",
            serve_ui=False,
            ui_host="127.0.0.1",
            ui_port=8765,
            ui_dist_dir=None,
        ),
        session_repository=repository,
        client=object(),
        system_prompt="system",
        agents_system_prompt=None,
        next_message_seed="task",
    )
    state = DefaultAgentLoopState(active_session_id="sess-1", initial_worktree_session=None)

    exit_code = loop._process_response(
        context=context,
        state=state,
        result={
            "latest_session_id": "sess-1",
            "worktree_session": {"path": str(tmp_path / "wt"), "branch": "codex-loop-1"},
            "conversation_log_path": str(tmp_path / "conversation.json"),
            "exit_code": 0,
        },
    )

    assert exit_code == 0
    assert repository.saved is not None
    assert repository.saved.session_id == "sess-1"
    assert repository.saved.metadata.get("repo_path") == str(tmp_path)
    output = capsys.readouterr().out
    assert "Resume commands:" in output
    assert "sla resume --config" in output

