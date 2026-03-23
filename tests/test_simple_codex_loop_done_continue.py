from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

from sla.config import resolve_commit_message_model
from sla.infrastructure.session_manager import SessionManager
from sla.presentation.tui import prompts as tui_prompts


def _load_module():
    module_path = Path(__file__).resolve().parents[1] / "src" / "sla" / "simple_codex_loop.py"
    spec = importlib.util.spec_from_file_location("simple_codex_loop_module", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_resolve_commit_message_model_prefers_models_when_model_missing() -> None:
    selected = resolve_commit_message_model(
        manager_model=None,
        manager_models=["provider-a-model", "provider-b-model"],
    )

    assert selected == "provider-a-model"


def test_prompt_next_task_after_done_uses_manager_prompt(monkeypatch) -> None:
    module = _load_module()
    captured: list[tuple[str, str]] = []

    def _fake_prompt_input(prompt_text: str, profile: str = "default") -> str:
        captured.append((prompt_text, profile))
        return "new task"

    monkeypatch.setattr(tui_prompts, "prompt_input", _fake_prompt_input)

    value = module.prompt_next_task_after_done()

    assert value == "new task"
    assert captured == [("manager> ", "manager")]


def test_main_continues_after_done_until_user_exits(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "follow-up task", "exit"])
    dispatched_tasks: list[str] = []
    seen_resume_values: list[str | None] = []
    saved_payload: dict[str, object] = {}
    decisions = iter(
        [
            {"done": True, "next_task": "", "reason": "done once"},
            {"done": True, "next_task": "", "reason": "done twice"},
        ]
    )

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    def _fake_run_codex_exec(**kwargs):
        dispatched_tasks.append(kwargs["task"])
        seen_resume_values.append(kwargs.get("resume_session_id"))
        session_id = "sess_123" if len(dispatched_tasks) == 1 else None
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": session_id,
            "session_id_missing": session_id is None,
            "token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "command": ["codex", "exec"],
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, payload: saved_payload.update(payload))

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "4"])

    exit_code = module.main()

    assert exit_code == 0
    assert len(dispatched_tasks) == 2
    assert dispatched_tasks[0] == "initial task"
    assert dispatched_tasks[1] == "follow-up task"
    assert seen_resume_values == [None, "sess_123"]
    assert saved_payload["status"] == "done"
    assert len(saved_payload["rounds"]) == 2
    assert saved_payload["rounds"][0]["round"] == 1
    assert "presentation" not in saved_payload
    assert saved_payload["codex_token_usage_total"] == {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30}
    assert saved_payload["codex_session_id"] == "sess_123"
    assert isinstance(saved_payload["sla_session_id"], str)
    assert saved_payload["sla_session_id"]
    assert saved_payload["session"]["session_id"] == "sess_123"
    assert saved_payload["session"]["status"] == "done"
    assert saved_payload["session"]["entries"][0]["content"] == "initial task"
    assert saved_payload["session"]["entries"][2]["content"] == "ok"
    assert saved_payload["session"]["entries"][2]["nested_dialogues"][0]["role"] == "user"
    assert saved_payload["session"]["metadata"]["round_count"] == 2


def test_main_ctrl_c_stops_current_loop_and_returns_to_task_prompt(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "retry task", "exit"])
    dispatched_tasks: list[str] = []
    saved_payload: dict[str, object] = {}
    history_entries: list[tuple[str, str]] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done after retry"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(module, "append_prompt_history", lambda profile, entry: history_entries.append((profile, entry)))

    def _fake_run_codex_exec(**kwargs):
        dispatched_tasks.append(kwargs["task"])
        if len(dispatched_tasks) == 1:
            raise KeyboardInterrupt
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 8, "output_tokens": 3, "total_tokens": 11},
            "command": ["codex", "exec"],
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, payload: saved_payload.update(payload))

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])

    exit_code = module.main()

    assert exit_code == 0
    assert len(dispatched_tasks) == 2
    assert dispatched_tasks[0] == "initial task"
    assert dispatched_tasks[1] == "retry task"
    assert history_entries == [("task", module.TASK_CANCELLED_HISTORY_ENTRY)]
    assert saved_payload["status"] == "done"
    assert len(saved_payload["rounds"]) == 1
    assert saved_payload["rounds"][0]["round"] == 1
    assert saved_payload["codex_token_usage_total"] == {"input_tokens": 8, "output_tokens": 3, "total_tokens": 11}
    assert saved_payload["session"]["session_id"] == "sess_123"
    assert saved_payload["session"]["status"] == "done"
    assert saved_payload["session"]["entries"][0]["content"] == "retry task"


def test_main_route_user_does_not_exit_loop(monkeypatch, tmp_path: Path, capsys) -> None:
    module = _load_module()
    prompt_calls = {"count": 0}

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())

    def _fake_prompt_input(*_args, **_kwargs):  # noqa: ANN002, ANN003
        if prompt_calls["count"] == 0:
            prompt_calls["count"] += 1
            return "hello"
        raise EOFError

    monkeypatch.setattr(tui_prompts, "prompt_input", _fake_prompt_input)
    monkeypatch.setattr(
        module.main_agent_loop.MainAgentLoop,
        "explain_user_message_plan",
        lambda self, *, user_message, goal=None: {"route": "user", "content": "Hello from manager."},
    )
    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("run_codex_exec should not be called")),
    )
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])
    exit_code = module.main()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "main agent> Hello from manager." in output
    assert "No message provided." not in output


def test_main_passes_resume_session_id_to_first_round(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "exit"])
    seen_resume_values: list[str | None] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    def _fake_run_codex_exec(**kwargs):
        seen_resume_values.append(kwargs.get("resume_session_id"))
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "command": ["codex", "exec"],
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(
        sys,
        "argv",
        ["simple_codex_loop.py", "resume", "--config", "dummy", "--max-rounds", "2", "sess_seed_001"],
    )

    exit_code = module.main()

    assert exit_code == 0
    assert seen_resume_values == ["sess_seed_001"]


def test_main_resume_from_conversation_log_restores_worktree_session(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "exit"])
    seen_worktree_values: list[dict[str, object] | None] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            use_git_worktree=True,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        '{"session_ref":{"session_id":"sess_seed_001","init_time":"2026-03-22-12-30"},"session":{"session_id":"sess_seed_001"},"worktree_session":{"path":"/tmp/worktree-1","branch":"codex-loop-1","session_id":"sess_seed_001"}}',
        encoding="utf-8",
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    def _fake_run_codex_exec(**kwargs):
        seen_worktree_values.append(kwargs.get("worktree_session"))
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_seed_001",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "command": ["codex", "exec"],
            "worktree_session": {"path": "/tmp/worktree-1", "branch": "codex-loop-1", "session_id": "sess_seed_001"},
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(
        sys,
        "argv",
        ["simple_codex_loop.py", "resume", "--config", "dummy", "--max-rounds", "2", str(conversation_path)],
    )

    exit_code = module.main()

    assert exit_code == 0
    assert seen_worktree_values == [
        {"path": "/tmp/worktree-1", "branch": "codex-loop-1", "session_id": "sess_seed_001"}
    ]


def test_main_resume_by_session_id_restores_worktree_from_session_repository(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "exit"])
    seen_worktree_values: list[dict[str, object] | None] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            use_git_worktree=True,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    sessions_dir = tmp_path / ".sla" / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    (sessions_dir / "sess_seed_001.json").write_text(
        '{"session_id":"sess_seed_001","worktree":{"path":"/tmp/worktree-1","branch":"codex-loop-1","base_branch":"main","created_at":"2026-03-22T00:00:00+00:00"},"status":"active","created_at":"2026-03-22T00:00:00+00:00","updated_at":"2026-03-22T00:00:00+00:00","metadata":{}}',
        encoding="utf-8",
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    def _fake_run_codex_exec(**kwargs):
        seen_worktree_values.append(kwargs.get("worktree_session"))
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_seed_001",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "command": ["codex", "exec"],
            "worktree_session": {"path": "/tmp/worktree-1", "branch": "codex-loop-1", "session_id": "sess_seed_001"},
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(
        sys,
        "argv",
        ["simple_codex_loop.py", "resume", "--config", "dummy", "--max-rounds", "2", "sess_seed_001"],
    )

    exit_code = module.main()

    assert exit_code == 0
    assert seen_worktree_values == [
        {"path": "/tmp/worktree-1", "branch": "codex-loop-1", "session_id": "sess_seed_001"}
    ]


def test_main_persists_active_worktree_session_in_conversation_payload(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["task", "exit"])
    saved_payload: dict[str, object] = {}
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            use_git_worktree=True,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
            "worktree_session": {
                "path": str(tmp_path / ".sla/worktrees" / "loop-1"),
                "branch": "codex-loop-1",
                "session_id": "sess_123",
            },
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, payload: saved_payload.update(payload))

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])
    exit_code = module.main()

    assert exit_code == 0
    assert saved_payload["worktree_session"] == {
        "path": str(tmp_path / ".sla/worktrees" / "loop-1"),
        "branch": "codex-loop-1",
        "session_id": "sess_123",
    }
    assert saved_payload["session"]["metadata"]["active_worktree_session"] == saved_payload["worktree_session"]
    assert saved_payload["system_state"]["current_session_id"] == "sess_123"
    assert saved_payload["system_state"]["current_worktree_path"] == str(tmp_path / ".sla/worktrees" / "loop-1")
    assert saved_payload["system_state"]["worktrees"][str(tmp_path / ".sla/worktrees" / "loop-1")]["branch"] == "codex-loop-1"


def test_main_persists_active_worktree_session_to_session_repository(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["task", "exit"])
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            use_git_worktree=True,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
            "worktree_session": {
                "path": str(tmp_path / ".sla/worktrees" / "loop-1"),
                "branch": "codex-loop-1",
                "session_id": "sess_123",
            },
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])
    exit_code = module.main()

    assert exit_code == 0
    persisted_path = tmp_path / ".sla" / "sessions" / "sess_123.json"
    assert persisted_path.exists()
    persisted_text = persisted_path.read_text(encoding="utf-8")
    assert '"status": "active"' in persisted_text
    assert '"path": "' + str(tmp_path / ".sla/worktrees" / "loop-1") + '"' in persisted_text


def test_main_prints_resume_commands_on_exit(monkeypatch, tmp_path: Path, capsys) -> None:
    module = _load_module()
    prompts = iter(["task", "exit"])
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            "command": ["codex", "exec"],
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)
    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])

    exit_code = module.main()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "Resume commands:" in output
    assert "sla resume --config dummy sess_123" in output


def test_resume_command_prints_resume_commands_on_exit(monkeypatch, tmp_path: Path, capsys) -> None:
    module = _load_module()
    prompts = iter(["task", "exit"])
    seen_resume_values: list[str | None] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    def _fake_run_codex_exec(**kwargs):
        seen_resume_values.append(kwargs.get("resume_session_id"))
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_789",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            "command": ["codex", "exec"],
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["simple_codex_loop.py", "resume", "--config", "dummy", "--max-rounds", "2", "sess_seed_001"],
    )

    exit_code = module.main()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert seen_resume_values == ["sess_seed_001"]
    assert "Resume commands:" in output
    assert "sla resume --config dummy sess_789" in output


def test_conversation_log_path_always_uses_sla_session_id(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["task", "exit"])
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])
    saved_payload: dict[str, object] = {}
    seen_path_session_ids: list[str | None] = []

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_codex_123",
            "session_id_missing": False,
            "token_usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            "command": ["codex", "exec"],
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))

    def _fake_resolve_conversation_log_path(path_text, rounds, session=None):
        if isinstance(session, dict):
            seen_path_session_ids.append(session.get("session_id"))
        else:
            seen_path_session_ids.append(None)
        return tmp_path / "conversation.json"

    monkeypatch.setattr(module, "resolve_conversation_log_path", _fake_resolve_conversation_log_path)
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, payload: saved_payload.update(payload))
    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])

    exit_code = module.main()

    assert exit_code == 0
    assert isinstance(saved_payload.get("sla_session_id"), str)
    assert saved_payload["sla_session_id"]
    assert seen_path_session_ids
    assert all(value == saved_payload["sla_session_id"] for value in seen_path_session_ids)


def test_main_routes_user_task_through_main_agent_before_codex(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    from sla.command import run_command as run_command_module

    prompts = iter(["original user task", "exit"])
    dispatched_tasks: list[str] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done"}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        run_command_module.MainAgentLoop,
        "explain_user_message",
        lambda self, *, user_message, goal=None: f"MAIN::{user_message}",
    )

    def _fake_run_codex_exec(**kwargs):
        dispatched_tasks.append(kwargs["task"])
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])

    exit_code = module.main()

    assert exit_code == 0
    assert dispatched_tasks == ["MAIN::original user task"]


def test_main_emits_task_done_notifications(monkeypatch, tmp_path: Path, capsys) -> None:
    module = _load_module()
    from sla.presentation.tui import event_observer as event_observer_module

    prompts = iter(["task", "exit"])
    decisions = iter([{"done": True, "next_task": "", "reason": "finished"}])
    seen_desktop_notifications: list[tuple[str, str]] = []

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
        notification=SimpleNamespace(enabled=True),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        module.main_agent_loop.MainAgentLoop,
        "explain_user_message_plan",
        lambda self, *, user_message, goal=None: {"route": "sub_agent", "content": user_message},
    )
    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)
    monkeypatch.setattr(
        event_observer_module,
        "send_desktop_notification_with_reason",
        lambda *, title, message: (seen_desktop_notifications.append((title, message)) or True, None),
    )

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])
    exit_code = module.main()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "[Toast]" not in output
    assert "[Notification]" not in output
    assert seen_desktop_notifications == [("SLA", "Task is done.")]

def test_main_routes_judge_next_task_through_main_agent_before_codex(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    from sla.command import run_command as run_command_module

    prompts = iter(["original user task", "exit"])
    dispatched_tasks: list[str] = []
    decisions = iter(
        [
            {"done": False, "next_task": "follow-up work", "reason": "continue"},
            {"done": True, "next_task": "", "reason": "done"},
        ]
    )

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(
        run_command_module.MainAgentLoop,
        "explain_user_message",
        lambda self, *, user_message, goal=None: f"MAIN::{user_message}",
    )

    def _fake_run_codex_exec(**kwargs):
        dispatched_tasks.append(kwargs["task"])
        return {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
        }

    monkeypatch.setattr(module, "run_codex_exec", _fake_run_codex_exec)
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "3"])

    exit_code = module.main()

    assert exit_code == 0
    assert dispatched_tasks == ["MAIN::original user task", "MAIN::follow-up work"]


def test_main_does_not_auto_merge_when_judge_allows_merge(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "exit"])
    merge_calls: list[dict[str, object]] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done", "allow_merge": True}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            use_git_worktree=True,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
            "worktree_session": {"path": str(tmp_path / ".sla/worktrees" / "loop-1"), "branch": "codex-loop-1"},
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)
    monkeypatch.setattr(
        module,
        "merge_codex_worktree",
        lambda **kwargs: merge_calls.append(kwargs) or {"merged": True, "merged_branch": "codex-loop-1"},
    )

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])
    exit_code = module.main()

    assert exit_code == 0
    assert merge_calls == []


def test_main_merges_worktree_when_user_inputs_merge_command(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    prompts = iter(["initial task", "/merge", "exit"])
    merge_calls: list[dict[str, object]] = []
    decisions = iter([{"done": True, "next_task": "", "reason": "done", "allow_merge": False}])

    proxy = SimpleNamespace(to_env=lambda: ({}, False))
    cfg = SimpleNamespace(
        workers=SimpleNamespace(
            repo_path=str(tmp_path),
            codex_bin="codex",
            model=None,
            skip_git_repo_check=False,
            full_auto=False,
            use_git_worktree=True,
            proxy=proxy,
        ),
        manager=SimpleNamespace(
            models=[],
            model="gpt-5.4-mini",
            base_url=None,
            api_key="test-key",
            api_key_env=None,
        ),
    )

    monkeypatch.setattr(module, "load_supervisor_config", lambda _path: cfg)
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: object())
    monkeypatch.setattr(tui_prompts, "prompt_input", lambda *_args, **_kwargs: next(prompts))

    monkeypatch.setattr(
        module,
        "run_codex_exec",
        lambda **_kwargs: {
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "final_message": "ok",
            "session_id": "sess_123",
            "session_id_missing": False,
            "token_usage": {},
            "command": ["codex", "exec"],
            "worktree_session": {"path": str(tmp_path / ".sla/worktrees" / "loop-1"), "branch": "codex-loop-1"},
        },
    )
    monkeypatch.setattr(module.main_agent_loop, "judge_next_step", lambda **_kwargs: next(decisions))
    monkeypatch.setattr(module, "resolve_conversation_log_path", lambda **_kwargs: tmp_path / "conversation.json")
    monkeypatch.setattr(module, "write_conversation_log", lambda _path, _payload: None)
    monkeypatch.setattr(
        module,
        "merge_codex_worktree",
        lambda **kwargs: merge_calls.append(kwargs) or {"merged": True, "merged_branch": "codex-loop-1"},
    )

    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy", "--max-rounds", "2"])
    exit_code = module.main()

    assert exit_code == 0
    assert len(merge_calls) == 1
    assert merge_calls[0]["worktree_session"]["branch"] == "codex-loop-1"


def test_build_round_messages_appends_judge_user_prompt() -> None:
    module = _load_module()

    codex_result = {"final_message": "worker output", "stderr": ""}
    decision = {
        "done": False,
        "next_task": "do next",
        "reason": "continue",
        "allow_merge": False,
        "user_prompt": "Judge says continue with step 2.",
    }

    messages = module.main_agent_loop.build_round_messages("task 1", codex_result, decision)

    assert messages[-1] == {"role": "judge", "content": "Judge says continue with step 2."}


def test_judge_next_step_fallback_contains_user_prompt() -> None:
    module = _load_module()

    decision = module.main_agent_loop.judge_next_step(
        client=object(),
        judge_model="gpt-5.4-mini",
        goal="goal",
        last_task="task",
        codex_result={"returncode": 1, "final_message": "", "stderr": "boom"},
    )

    assert isinstance(decision.get("user_prompt"), str)
    assert decision["user_prompt"]


def test_main_agent_prepare_task_uses_model_history() -> None:
    module = _load_module()
    history = SessionManager(max_messages=4)
    history.add_message(role="user", content="older-user")
    history.add_message(role="assistant", content="older-assistant")
    captured: dict[str, object] = {}

    class _FakeClient:
        class _Chat:
            class _Completions:
                @staticmethod
                def create(**kwargs):
                    captured.update(kwargs)
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                message=SimpleNamespace(
                                    content='{"to_user": "", "to_sub_agent": "rewritten task"}'
                                )
                            )
                        ]
                    )

            completions = _Completions()

        chat = _Chat()

    result = module.main_agent_loop.main_agent_prepare_task(
        client=_FakeClient(),
        manager_model="gpt-5.4-mini",
        user_task="raw task",
        goal="goal",
        session_manager=history,
        session_limit=2,
    )

    assert result == "rewritten task"
    sent_messages = captured["messages"]
    assert isinstance(sent_messages, list)
    assert sent_messages[0]["role"] == "system"
    assert captured["response_format"] == {"type": "json_object"}
    assert sent_messages[1:] == [
        {"role": "user", "content": "older-user"},
        {"role": "assistant", "content": "older-assistant"},
        {"role": "user", "content": '{"goal": "goal", "user_task": "raw task"}'},
    ]
    assert history.get_recent(2) == [
        {"role": "user", "content": '{"goal": "goal", "user_task": "raw task"}'},
        {"role": "assistant", "content": result},
    ]


def test_judge_next_step_uses_model_history() -> None:
    module = _load_module()
    history = SessionManager(max_messages=4)
    history.add_message(role="user", content="judge-user-1")
    history.add_message(role="assistant", content="judge-assistant-1")
    captured: dict[str, object] = {}

    class _FakeClient:
        class _Chat:
            class _Completions:
                @staticmethod
                def create(**kwargs):
                    captured.update(kwargs)
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                message=SimpleNamespace(
                                    content='{"done": true, "next_task": "", "reason": "ok", "allow_merge": false}'
                                )
                            )
                        ]
                    )

            completions = _Completions()

        chat = _Chat()

    decision = module.main_agent_loop.judge_next_step(
        client=_FakeClient(),
        judge_model="gpt-5.4-mini",
        goal="goal",
        last_task="task",
        codex_result={"returncode": 0, "final_message": "ok", "stderr": ""},
        session_manager=history,
        session_limit=2,
    )

    assert decision["done"] is True
    sent_messages = captured["messages"]
    assert isinstance(sent_messages, list)
    assert sent_messages[0]["role"] == "system"
    assert sent_messages[1]["content"] == "judge-user-1"
    assert sent_messages[2]["content"] == "judge-assistant-1"
    assert sent_messages[3]["role"] == "user"
    assert '"goal": "goal"' in sent_messages[3]["content"]
    assert history.get_recent(2)[1]["role"] == "assistant"
