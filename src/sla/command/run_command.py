from __future__ import annotations

import argparse
import json
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from sla.presentation.tui.statusline import _render_statusline, _resolve_statusline_worktree_name
from sla.services import AgentRenderQueues, MainAgentLoop, SessionManager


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


def _extract_total_tokens(usage: Any) -> int:
    if not isinstance(usage, dict):
        return 0
    total = usage.get("total_tokens")
    if isinstance(total, int):
        return total
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if isinstance(input_tokens, int) or isinstance(output_tokens, int):
        return int(input_tokens or 0) + int(output_tokens or 0)
    return 0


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


def run_loop_command(args: argparse.Namespace, deps: RunLoopDeps) -> int:
    queues = AgentRenderQueues()

    def _render_print(message: str, *, stderr: bool = False) -> None:
        if stderr:
            queues.emit_stderr(message)
        else:
            queues.emit_stdout(message)
        for item in queues.drain_agent_to_render():
            print(item.text)

    def _push_render_input(raw: str | None) -> None:
        if raw is None:
            queues.push_exit()
            return
        if raw.strip() == "/merge":
            queues.push_merge()
            return
        queues.push_task(raw)

    config = deps.load_supervisor_config(Path(args.config) if args.config else None)

    repo_path = Path(args.repo_path or config.workers.repo_path).resolve()
    codex_bin = args.codex_bin or config.workers.codex_bin
    codex_model = args.codex_model if args.codex_model is not None else config.workers.model
    skip_git_repo_check = config.workers.skip_git_repo_check
    full_auto = config.workers.full_auto
    use_git_worktree = getattr(config.workers, "use_git_worktree", True)
    proxy_env, clear_proxy_env = config.workers.proxy.to_env()

    manager_models = [m for m in (config.manager.models or []) if m]
    manager_model = (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
    judge_model = args.judge_model or (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
    commit_message_model = deps.resolve_commit_message_model(config.manager.model, manager_models)
    manager_cfg = config.manager
    if args.base_url is not None:
        base_url = args.base_url
    else:
        base_url = manager_cfg.base_url

    if args.api_key is not None:
        api_key = args.api_key
    else:
        api_key = manager_cfg.api_key

    if not api_key:
        _render_print("Missing API key. Provide manager.api_key in config, or --api-key.")
        return 2

    client = deps.openai_client_factory(api_key=api_key, base_url=base_url)
    next_message_seed = args.task.strip() if args.task else None
    if args.task is not None and not next_message_seed:
        _render_print("Empty message.")
        return 2

    goal = ""
    current_message = ""
    active_session_id = SessionManager.normalize_session_id(deps.resolve_resume_session_id(args.resume))

    if args.resume and not active_session_id:
        _render_print(
            "Invalid --resume value. Provide a non-empty session id, or a conversation log with session.id "
            "."
        )
        return 2

    if active_session_id:
        _render_print(f"Resume session: {active_session_id}")

    final_status = "no_task"
    exit_code = 1
    worktree_session: dict[str, Any] | None = None
    sla_session_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    conversation_log_path = Path(args.conversation_log).resolve()
    conversation_session = SessionManager(
        max_messages=1,
        auto_flush=True,
        write_conversation_log=deps.write_conversation_log,
    )
    conversation_session.start_conversation(
        repo_path=str(repo_path),
        goal=goal,
        status="running",
        codex_session_id=active_session_id,
        sla_session_id=sla_session_id,
        max_rounds=args.max_rounds,
        created_at=created_at,
    )
    conversation_log_path = conversation_session.sync_conversation_log_path(
        path_text=args.conversation_log,
        resolve_conversation_log_path=deps.resolve_conversation_log_path,
        session_id=sla_session_id,
    )
    conversation_session.flush()
    session_round_count = 0
    statusline_total_tokens = 0
    statusline_worktree_name = _resolve_statusline_worktree_name(repo_path, worktree_session)
    main_agent_loop = MainAgentLoop(
        client=client,
        manager_model=manager_model,
        system_prompt=deps.main_agent_system_prompt,
        judge_model=judge_model,
        judge_next_step=deps.judge_next_step,
    )

    def _refresh_statusline() -> None:
        deps.set_prompt_statusline(
            _render_statusline(
                statusline_worktree_name,
                statusline_total_tokens,
                active_session_id,
                sla_session_id,
            )
        )

    def _merge_if_requested(trigger: str) -> None:
        nonlocal worktree_session
        nonlocal statusline_worktree_name
        merge_result = deps.merge_codex_worktree(
            base_repo_path=repo_path,
            worktree_session=worktree_session,
        )
        if merge_result.get("merged"):
            _render_print(f"[Worktree] merged by {trigger}: {merge_result.get('merged_branch')}")
            worktree_session = None
            statusline_worktree_name = _resolve_statusline_worktree_name(repo_path, worktree_session)
            _refresh_statusline()
            return
        if merge_result.get("skipped"):
            _render_print(f"[Worktree] merge skipped by {trigger}: {merge_result.get('reason')}")
            return
        _render_print(f"[Worktree] merge failed by {trigger}: {json.dumps(merge_result, ensure_ascii=False)}")

    deps.set_prompt_statusline(
        _render_statusline(
            statusline_worktree_name,
            statusline_total_tokens,
            active_session_id,
            sla_session_id,
        )
    )
    try:
        while True:
            if next_message_seed is not None:
                _push_render_input(next_message_seed)
            else:
                _push_render_input(deps.prompt_task())
            next_message_seed = None

            incoming = queues.pop_render_to_agent()
            if incoming.kind == "exit":
                if not conversation_session.has_rounds():
                    _render_print("No message provided.")
                    return 2
                final_status = "stopped_by_user"
                exit_code = 0
                break
            if incoming.kind == "merge":
                _merge_if_requested("/merge")
                continue
            user_message = incoming.text or ""

            goal = user_message
            current_message = main_agent_loop.explain_user_message(user_message=user_message, goal=goal)
            session_round_count = 0
            final_status = "max_rounds_reached"
            exit_code = 1
            _render_print(f"[Main Agent] message for codex:\n{current_message}")

            try:
                while True:
                    if session_round_count >= args.max_rounds:
                        break
                    session_round_count += 1
                    round_number = session_round_count
                    _render_print(f"\n[Round {round_number}] message: {current_message}")
                    codex_result = deps.run_codex_exec(
                        task=current_message,
                        repo_path=repo_path,
                        codex_bin=codex_bin,
                        codex_model=codex_model,
                        skip_git_repo_check=skip_git_repo_check,
                        full_auto=full_auto,
                        proxy_env=proxy_env,
                        clear_proxy_env=clear_proxy_env,
                        use_git_worktree=use_git_worktree,
                        timeout_seconds=args.codex_timeout_seconds,
                        commit_message_api_key=api_key,
                        commit_message_base_url=base_url,
                        commit_message_model=commit_message_model,
                        resume_session_id=active_session_id,
                        worktree_session=worktree_session,
                    )
                    if isinstance(codex_result.get("worktree_session"), dict):
                        worktree_session = codex_result["worktree_session"]
                    round_session_id = SessionManager.normalize_session_id(codex_result.get("session_id")) or active_session_id
                    if round_session_id:
                        active_session_id = round_session_id
                    statusline_worktree_name = _resolve_statusline_worktree_name(repo_path, worktree_session)
                    statusline_total_tokens += _extract_total_tokens(codex_result.get("token_usage"))
                    _refresh_statusline()
                    _render_print(f"[Round {round_number}] codex returncode: {codex_result['returncode']}")
                    if codex_result["final_message"]:
                        _render_print(f"[Round {round_number}] codex final:\n{codex_result['final_message']}")
                    elif codex_result["stderr"]:
                        _render_print(
                            f"[Round {round_number}] codex stderr tail:\n"
                            + "\n".join(codex_result["stderr"].splitlines()[-20:])
                        )
                    main_agent_loop.record_codex_exchange(codex_task=current_message, codex_result=codex_result)
                    activity_summary = codex_result.get("activity_summary") or deps.freeze_activity_summary(deps.new_activity_summary())
                    _render_print(f"[Round {round_number}] codex actions: {deps.format_activity_summary(activity_summary)}")
                    _render_print(f"[Round {round_number}] codex tokens: {deps.format_token_usage(codex_result.get('token_usage'))}")

                    decision = main_agent_loop.evaluate_next_step(
                        goal=goal,
                        last_task=current_message,
                        codex_result=codex_result,
                    )
                    _render_print(f"[Round {round_number}] judge: {json.dumps(decision, ensure_ascii=False)}")
                    judge_user_prompt = main_agent_loop.extract_user_prompt(decision)

                    round_record = {
                        "round": round_number,
                        "message": current_message,
                        "task": current_message,
                        "codex_returncode": codex_result["returncode"],
                        "session_id": round_session_id,
                        "session_id_missing": round_session_id is None,
                        "codex_token_usage": codex_result.get("token_usage"),
                        "codex_activity_summary": activity_summary,
                        "codex_final_message": codex_result["final_message"],
                        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
                        "judge_decision": decision,
                        "judge_user_prompt": judge_user_prompt,
                        "messages": deps.build_round_messages(current_message, codex_result, decision),
                    }
                    running_session_id = conversation_session.resolve_latest_session_id(active_session_id)
                    if round_session_id and not running_session_id:
                        running_session_id = round_session_id
                    conversation_session.record_round(
                        round_record,
                        goal=goal,
                        status="running",
                        codex_session_id=running_session_id,
                    )
                    resolved_running_path = conversation_session.sync_conversation_log_path(
                        path_text=args.conversation_log,
                        resolve_conversation_log_path=deps.resolve_conversation_log_path,
                        session_id=sla_session_id,
                    )
                    if resolved_running_path != conversation_log_path:
                        conversation_log_path = resolved_running_path
                        conversation_session.flush()

                    if decision["done"]:
                        if judge_user_prompt:
                            _render_print(f"\n[Judge -> User] {judge_user_prompt}")
                        while True:
                            _push_render_input(deps.prompt_next_task_after_done())
                            follow_up = queues.pop_render_to_agent()
                            if follow_up.kind == "exit":
                                final_status = "done"
                                exit_code = 0
                                break
                            if follow_up.kind == "merge":
                                _merge_if_requested("/merge")
                                continue
                            session_round_count = 0
                            next_goal = follow_up.text or ""
                            goal = next_goal
                            current_message = main_agent_loop.explain_user_message(user_message=next_goal, goal=goal)
                            _render_print(f"[Main Agent] message for codex:\n{current_message}")
                            break
                        if final_status == "done":
                            break
                        continue

                    next_message = ""
                    next_message_value = decision.get("next_message")
                    if isinstance(next_message_value, str) and next_message_value.strip():
                        next_message = next_message_value.strip()
                    elif isinstance(decision.get("next_task"), str) and decision.get("next_task").strip():
                        next_message = decision.get("next_task").strip()
                    if not next_message:
                        _render_print("\nStop: judge did not provide next_message/next_task.")
                        final_status = "missing_next_task"
                        exit_code = 1
                        break
                    current_message = main_agent_loop.explain_user_message(user_message=next_message, goal=goal)
                    _render_print(f"[Main Agent] message for codex:\n{current_message}")
                    main_agent_loop.set_current_message(current_message)
            except KeyboardInterrupt:
                deps.append_prompt_history("task", deps.task_cancelled_history_entry)
                _render_print("\nLoop interrupted by Ctrl+C. Returning to task prompt.")
                session_round_count = 0
                continue

            if final_status == "max_rounds_reached":
                _render_print("\nStop: reached max rounds.")
            session_round_count = 0

            break
    finally:
        deps.clear_prompt_statusline()

    latest_session_id = conversation_session.resolve_latest_session_id(active_session_id)

    conversation_session.update_conversation(
        goal=goal,
        status=final_status,
        codex_session_id=latest_session_id,
    )
    resolved_final_path = conversation_session.sync_conversation_log_path(
        path_text=args.conversation_log,
        resolve_conversation_log_path=deps.resolve_conversation_log_path,
        session_id=sla_session_id,
    )
    if resolved_final_path != conversation_log_path:
        conversation_log_path = resolved_final_path
    conversation_session.flush()
    conversation_session.get_conversation_payload()
    _render_print(f"Conversation log written to: {conversation_log_path}")
    _render_print("Conversation JSON endpoint (when UI is running): /api/conversation")
    for resume_line in _build_resume_hints(
        config_path=args.config,
        session_id=latest_session_id,
        conversation_log_path=conversation_log_path,
    ):
        _render_print(resume_line)

    if args.serve_ui:
        deps.serve_conversation_ui(
            path=conversation_log_path,
            host=args.ui_host,
            port=args.ui_port,
            ui_dist_dir=Path(args.ui_dist_dir).resolve() if args.ui_dist_dir else None,
        )

    return exit_code
