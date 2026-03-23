from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Callable

from openai import OpenAI

import sla.domain.main_agent_loop as main_agent_loop
from sla.domain.activity_summary import format_activity_summary, freeze_activity_summary, new_activity_summary
from sla.domain.main_agent_loop import MainAgentLoop
from sla.domain.repositories.session_repository import SessionRepository
from sla.infrastructure.prompts.prompts import MAIN_AGENT_SYSTEM_PROMPT
from sla.infrastructure.session_store import read_latest_worktree_session_from_conversation_log, resolve_resume_session_id
from sla.presentation.tui.input import append_prompt_history, clear_prompt_statusline, set_prompt_statusline
from sla.presentation.tui.prompts import TASK_CANCELLED_HISTORY_ENTRY, prompt_next_task_after_done, prompt_task
from sla.presentation.tui.viewer import serve_conversation_ui
from sla.services.default_agent_loop import DefaultAgentLoop, build_main_agent_system_prompt, load_agents_system_prompt
from sla.utils.token_usage import format_token_usage


def resolve_resume_worktree_session(
    resume_value: str | None,
    *,
    read_from_log: Callable[[Path], dict[str, Any] | None] = read_latest_worktree_session_from_conversation_log,
) -> dict[str, Any] | None:
    if resume_value is None:
        return None
    value = resume_value.strip()
    if not value:
        return None
    candidate = Path(value).expanduser()
    if not candidate.exists() or not candidate.is_file():
        return None
    return read_from_log(candidate)


def run_loop(
    args: argparse.Namespace,
    *,
    load_supervisor_config: Any,
    run_codex_exec: Any,
    merge_codex_worktree: Any,
    resolve_conversation_log_path: Any,
    write_conversation_log: Any,
    openai_client_factory: Any = OpenAI,
    resolve_resume_session_id_fn: Any = resolve_resume_session_id,
    session_repository_factory: Any = SessionRepository,
    prompt_task_fn: Any = prompt_task,
    freeze_activity_summary_fn: Any = freeze_activity_summary,
    new_activity_summary_fn: Any = new_activity_summary,
    format_activity_summary_fn: Any = format_activity_summary,
    format_token_usage_fn: Any = format_token_usage,
    main_agent_system_prompt: str = MAIN_AGENT_SYSTEM_PROMPT,
    judge_next_step_fn: Any = main_agent_loop.judge_next_step,
    build_round_messages_fn: Any = main_agent_loop.build_round_messages,
    prompt_next_task_after_done_fn: Any = prompt_next_task_after_done,
    serve_conversation_ui_fn: Any = serve_conversation_ui,
    append_prompt_history_fn: Any = append_prompt_history,
    set_prompt_statusline_fn: Any = set_prompt_statusline,
    clear_prompt_statusline_fn: Any = clear_prompt_statusline,
    task_cancelled_history_entry: str = TASK_CANCELLED_HISTORY_ENTRY,
) -> int:
    agent_loop = DefaultAgentLoop(
        load_supervisor_config=load_supervisor_config,
        openai_client_factory=openai_client_factory,
        resolve_resume_session_id=resolve_resume_session_id_fn,
        resolve_resume_worktree_session=resolve_resume_worktree_session,
        session_repository_factory=session_repository_factory,
        prompt_task=prompt_task_fn,
        run_codex_exec=run_codex_exec,
        merge_codex_worktree=merge_codex_worktree,
        freeze_activity_summary=freeze_activity_summary_fn,
        new_activity_summary=new_activity_summary_fn,
        format_activity_summary=format_activity_summary_fn,
        format_token_usage=format_token_usage_fn,
        main_agent_system_prompt=main_agent_system_prompt,
        judge_next_step=judge_next_step_fn,
        build_round_messages=build_round_messages_fn,
        prompt_next_task_after_done=prompt_next_task_after_done_fn,
        resolve_conversation_log_path=resolve_conversation_log_path,
        write_conversation_log=write_conversation_log,
        serve_conversation_ui=serve_conversation_ui_fn,
        append_prompt_history=append_prompt_history_fn,
        set_prompt_statusline=set_prompt_statusline_fn,
        clear_prompt_statusline=clear_prompt_statusline_fn,
        task_cancelled_history_entry=task_cancelled_history_entry,
    )
    return agent_loop.run(args)


__all__ = [
    "MainAgentLoop",
    "build_main_agent_system_prompt",
    "load_agents_system_prompt",
    "resolve_resume_worktree_session",
    "run_loop",
]
