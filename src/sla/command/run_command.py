from __future__ import annotations

import argparse
import shlex
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from sla.presentation.tui.statusline import _render_statusline, _resolve_statusline_worktree_name
from sla.services import AgentLoopRunner, AgentRenderQueues, MainAgentLoop, SessionManager


class RunLoopDeps(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True, extra="forbid")

    load_supervisor_config: Any
    openai_client_factory: Any
    resolve_commit_message_model: Any
    resolve_resume_session_id: Any
    prompt_task: Any
    run_codex_exec: Any
    merge_codex_worktree: Any
    freeze_activity_summary: Any
    new_activity_summary: Any
    format_activity_summary: Any
    format_token_usage: Any
    main_agent_system_prompt: str
    judge_next_step: Any
    build_round_messages: Any
    prompt_next_task_after_done: Any
    resolve_conversation_log_path: Any
    write_conversation_log: Any
    serve_conversation_ui: Any
    append_prompt_history: Any
    set_prompt_statusline: Any
    clear_prompt_statusline: Any
    task_cancelled_history_entry: str


class RuntimeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config_path: str
    repo_path: Path
    codex_bin: str
    codex_model: str | None
    skip_git_repo_check: bool
    full_auto: bool
    use_git_worktree: bool
    proxy_env: dict[str, str]
    clear_proxy_env: bool
    manager_model: str
    judge_model: str
    commit_message_model: str | None
    base_url: str | None
    api_key: str | None
    max_rounds: int
    codex_timeout_seconds: int
    conversation_log: str
    resume: str | None
    task: str | None
    serve_ui: bool
    ui_host: str
    ui_port: int
    ui_dist_dir: Path | None

    @classmethod
    def from_config_and_args(
        cls,
        *,
        config: Any,
        args: argparse.Namespace,
        resolve_commit_message_model: Any,
    ) -> RuntimeConfig:
        manager_models = [m for m in (config.manager.models or []) if m]
        manager_model = (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
        judge_model = args.judge_model or (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
        manager_cfg = config.manager
        base_url = args.base_url if args.base_url is not None else manager_cfg.base_url
        api_key = args.api_key if args.api_key is not None else manager_cfg.api_key
        proxy_env, clear_proxy_env = config.workers.proxy.to_env()
        return cls(
            config_path=args.config,
            repo_path=Path(args.repo_path or config.workers.repo_path).resolve(),
            codex_bin=args.codex_bin or config.workers.codex_bin,
            codex_model=args.codex_model if args.codex_model is not None else config.workers.model,
            skip_git_repo_check=config.workers.skip_git_repo_check,
            full_auto=config.workers.full_auto,
            use_git_worktree=getattr(config.workers, "use_git_worktree", True),
            proxy_env=proxy_env,
            clear_proxy_env=clear_proxy_env,
            manager_model=manager_model,
            judge_model=judge_model,
            commit_message_model=resolve_commit_message_model(config.manager.model, manager_models),
            base_url=base_url,
            api_key=api_key,
            max_rounds=args.max_rounds,
            codex_timeout_seconds=args.codex_timeout_seconds,
            conversation_log=args.conversation_log,
            resume=args.resume,
            task=args.task,
            serve_ui=bool(args.serve_ui),
            ui_host=args.ui_host,
            ui_port=int(args.ui_port),
            ui_dist_dir=Path(args.ui_dist_dir).resolve() if args.ui_dist_dir else None,
        )


def run_loop_command(args: argparse.Namespace, deps: RunLoopDeps) -> int:
    queues = AgentRenderQueues()
    runtime: RuntimeConfig | None = None
    active_session_id: str | None = None

    def _build_resume_hints(*, config_path: str, session_id: str | None, conversation_log_path: Path) -> list[str]:
        quoted_config = shlex.quote(config_path)
        quoted_log_path = shlex.quote(str(conversation_log_path))
        lines = ["Resume commands:"]
        if session_id:
            quoted_session_id = shlex.quote(session_id)
            lines.append(f"  sla resume --config {quoted_config} {quoted_session_id}")
        else:
            lines.append("  session id unavailable in this run (cannot resume by session id)")
        lines.append(f"  sla resume --config {quoted_config} {quoted_log_path}")
        return lines

    def _render_event(event: str, payload: dict[str, Any]) -> str | None:
        if event == "plain_text":
            return str(payload.get("text") or "")
        if event == "statusline_update":
            if runtime is None:
                return None
            worktree_name = _resolve_statusline_worktree_name(runtime.repo_path, payload.get("worktree_session"))
            deps.set_prompt_statusline(
                _render_statusline(
                    worktree_name,
                    int(payload.get("total_tokens") or 0),
                    active_session_id,
                    "",
                )
            )
            return None
        if event == "statusline_clear":
            deps.clear_prompt_statusline()
            return None
        if event == "request_input":
            return None
        if event == "worktree_merged":
            return f"[Worktree] merged by {payload.get('trigger')}: {payload.get('merged_branch')}"
        if event == "worktree_merge_skipped":
            return f"[Worktree] merge skipped by {payload.get('trigger')}: {payload.get('reason')}"
        if event == "worktree_merge_failed":
            return f"[Worktree] merge failed by {payload.get('trigger')}: {payload.get('detail')}"
        if event == "main_agent_message":
            return f"[Main Agent] message for codex:\n{payload.get('message') or ''}"
        if event == "round_message":
            return f"\n[Round {payload.get('round')}] message: {payload.get('message') or ''}"
        if event == "round_codex_returncode":
            return f"[Round {payload.get('round')}] codex returncode: {payload.get('returncode')}"
        if event == "round_codex_final":
            return f"[Round {payload.get('round')}] codex final:\n{payload.get('final') or ''}"
        if event == "round_codex_stderr_tail":
            return f"[Round {payload.get('round')}] codex stderr tail:\n{payload.get('stderr_tail') or ''}"
        if event == "round_codex_actions":
            return f"[Round {payload.get('round')}] codex actions: {payload.get('summary') or ''}"
        if event == "round_codex_tokens":
            return f"[Round {payload.get('round')}] codex tokens: {payload.get('summary') or ''}"
        if event == "round_judge":
            return f"[Round {payload.get('round')}] judge: {payload.get('decision') or ''}"
        if event == "judge_user_prompt":
            return f"\n[Judge -> User] {payload.get('prompt') or ''}"
        if event == "conversation_log_written":
            return f"Conversation log written to: {payload.get('path')}"
        if event == "conversation_json_endpoint":
            return "Conversation JSON endpoint (when UI is running): /api/conversation"
        return str(payload.get("text") or "")

    def _render_pending_events() -> None:
        for item in queues.drain_agent_to_render():
            rendered = _render_event(item.event, item.payload)
            if rendered is not None:
                print(rendered)

    def _emit_event(event: str, payload: dict[str, Any] | None = None, *, channel: str = "stdout") -> None:
        queues.emit_event(event=event, payload=payload, channel=channel)
        _render_pending_events()

    def _request_input(kind: str) -> str | None:
        if kind == "next_task_after_done":
            return deps.prompt_next_task_after_done()
        return deps.prompt_task()

    config = deps.load_supervisor_config(Path(args.config) if args.config else None)
    runtime = RuntimeConfig.from_config_and_args(
        config=config,
        args=args,
        resolve_commit_message_model=deps.resolve_commit_message_model,
    )

    if not runtime.api_key:
        _emit_event("plain_text", {"text": "Missing API key. Provide manager.api_key in config, or --api-key."})
        return 2

    client = deps.openai_client_factory(api_key=runtime.api_key, base_url=runtime.base_url)
    next_message_seed = runtime.task.strip() if runtime.task else None
    if runtime.task is not None and not next_message_seed:
        _emit_event("plain_text", {"text": "Empty message."})
        return 2

    active_session_id = SessionManager.normalize_session_id(deps.resolve_resume_session_id(runtime.resume))

    if runtime.resume and not active_session_id:
        _emit_event(
            "plain_text",
            {
                "text": "Invalid --resume value. Provide a non-empty session id, or a conversation log with session.id ."
            },
        )
        return 2

    if active_session_id:
        _emit_event("plain_text", {"text": f"Resume session: {active_session_id}"})

    main_agent_loop = MainAgentLoop(
        client=client,
        manager_model=runtime.manager_model,
        system_prompt=deps.main_agent_system_prompt,
        judge_model=runtime.judge_model,
        judge_next_step=deps.judge_next_step,
    )
    runner = AgentLoopRunner(
        main_agent_loop=main_agent_loop,
        runtime_config=runtime,
        queues=queues,
        request_input=_request_input,
        emit_event=_emit_event,
        run_codex_exec=deps.run_codex_exec,
        merge_codex_worktree=deps.merge_codex_worktree,
        freeze_activity_summary=deps.freeze_activity_summary,
        new_activity_summary=deps.new_activity_summary,
        format_activity_summary=deps.format_activity_summary,
        format_token_usage=deps.format_token_usage,
        build_round_messages=deps.build_round_messages,
        resolve_conversation_log_path=deps.resolve_conversation_log_path,
        write_conversation_log=deps.write_conversation_log,
        append_prompt_history=deps.append_prompt_history,
        task_cancelled_history_entry=deps.task_cancelled_history_entry,
    )

    result = runner.run(
        initial_message_seed=next_message_seed,
        active_session_id=active_session_id,
    )

    _render_pending_events()

    conversation_log_path = Path(result["conversation_log_path"]).resolve()
    for line in _build_resume_hints(
        config_path=runtime.config_path,
        session_id=result.get("latest_session_id"),
        conversation_log_path=conversation_log_path,
    ):
        print(line)

    if runtime.serve_ui:
        deps.serve_conversation_ui(
            path=conversation_log_path,
            host=runtime.ui_host,
            port=runtime.ui_port,
            ui_dist_dir=runtime.ui_dist_dir,
        )

    return int(result["exit_code"])
