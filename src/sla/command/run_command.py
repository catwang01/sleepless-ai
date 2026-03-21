from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from openai import OpenAI
from pydantic import BaseModel, ConfigDict

from sla.models.session import Session
from sla.services import ModelHistoryManager


class RunLoopDeps(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True, extra="forbid")

    load_supervisor_config: Any
    resolve_commit_message_model: Any
    resolve_resume_session_id: Any
    prompt_task: Any
    run_codex_exec: Any
    merge_codex_worktree: Any
    freeze_activity_summary: Any
    new_activity_summary: Any
    format_activity_summary: Any
    format_token_usage: Any
    main_agent_prepare_task: Any
    judge_next_step: Any
    build_round_messages: Any
    prompt_next_task_after_done: Any
    summarize_token_usage: Any
    build_conversation_view: Any
    render_web_conversation: Any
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


def _resolve_statusline_worktree_name(repo_path: Path, worktree_session: dict[str, Any] | None) -> str:
    if isinstance(worktree_session, dict):
        path_value = worktree_session.get("path")
        if isinstance(path_value, str) and path_value.strip():
            name = Path(path_value).name.strip()
            if name:
                return name
    return repo_path.name


def _render_statusline(
    worktree_name: str,
    total_tokens: int,
    codex_session_id: str | None,
    sla_session_id: str | None,
) -> str:
    codex_sid = codex_session_id or "-"
    sla_sid = sla_session_id or "-"
    return (
        f"[worktree: {worktree_name}] [tokens: {max(0, total_tokens)}] "
        f"[codex_sid: {codex_sid}] [sla_sid: {sla_sid}]"
    )


def _resolve_latest_session_id(active_session_id: str | None, rounds: list[dict[str, Any]]) -> str | None:
    if isinstance(active_session_id, str) and active_session_id.strip():
        return active_session_id.strip()
    for round_record in reversed(rounds):
        if not isinstance(round_record, dict):
            continue
        session_id = round_record.get("session_id")
        if isinstance(session_id, str) and session_id.strip():
            return session_id.strip()
    return None


def _normalize_session_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _build_session_entries(rounds: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    session_entries: dict[str, dict[str, Any]] = {}
    entry_index = 1

    def _next_entry_key() -> str:
        nonlocal entry_index
        key = f"entry_{entry_index}"
        entry_index += 1
        return key

    for round_record in rounds:
        if not isinstance(round_record, dict):
            continue

        user_input = round_record.get("task")
        if not isinstance(user_input, str) or not user_input.strip():
            continue

        subagent_output = round_record.get("codex_final_message")
        if not isinstance(subagent_output, str) or not subagent_output.strip():
            subagent_output = ""

        judge_decision = round_record.get("judge_decision")
        judge_user_prompt = round_record.get("judge_user_prompt")
        final_response = ""
        if isinstance(judge_user_prompt, str) and judge_user_prompt.strip():
            final_response = judge_user_prompt.strip()
        elif isinstance(judge_decision, dict):
            final_response = json.dumps(judge_decision, ensure_ascii=False)

        turn_timestamp: Any = None
        messages = round_record.get("messages")
        if isinstance(messages, list):
            for message in messages:
                if not isinstance(message, dict):
                    continue
                for time_key in ("timestamp", "created_at", "time"):
                    value = message.get(time_key)
                    if isinstance(value, str) and value.strip():
                        turn_timestamp = value.strip()
                        break
                if turn_timestamp:
                    break

        common_state = {
            "round": round_record.get("round"),
            "session_id": round_record.get("session_id"),
            "codex_returncode": round_record.get("codex_returncode"),
            "session_id_missing": round_record.get("session_id_missing"),
        }

        session_entries[_next_entry_key()] = {
            "role": "user",
            "content": user_input.strip(),
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "user_input",
            },
        }
        session_entries[_next_entry_key()] = {
            "role": "main_agent",
            "content": user_input.strip(),
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "main_agent_output",
            },
        }

        nested_dialogues: dict[str, dict[str, Any]] = {}
        if isinstance(messages, list):
            nested_idx = 1
            for message in messages:
                if not isinstance(message, dict):
                    continue
                role = message.get("role")
                content = message.get("content")
                if not isinstance(role, str) or not isinstance(content, str):
                    continue
                nested_dialogues[f"dialogue_{nested_idx}"] = {
                    "role": role,
                    "content": content,
                    "timestamp": message.get("timestamp"),
                    "system_state": {
                        "source": "round_messages",
                    },
                }
                nested_idx += 1

        session_entries[_next_entry_key()] = {
            "role": "subagent",
            "content": subagent_output,
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "subagent_message",
                "stderr_tail": round_record.get("codex_stderr_tail"),
            },
            "nested_dialogues": nested_dialogues,
        }
        session_entries[_next_entry_key()] = {
            "role": "main_agent",
            "content": final_response,
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "main_agent_final_response",
                "done": judge_decision.get("done") if isinstance(judge_decision, dict) else None,
                "next_task": judge_decision.get("next_task") if isinstance(judge_decision, dict) else None,
            },
        }

    return session_entries


def run_loop_command(args: argparse.Namespace, deps: RunLoopDeps) -> int:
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
        print("Missing API key. Provide manager.api_key in config, or --api-key.")
        return 2

    client = OpenAI(api_key=api_key, base_url=base_url)
    next_task_seed = args.task.strip() if args.task else None
    if args.task is not None and not next_task_seed:
        print("Empty task.")
        return 2

    goal = ""
    current_task = ""
    rounds: list[dict[str, Any]] = []
    active_session_id = _normalize_session_id(deps.resolve_resume_session_id(args.resume))

    if args.resume and not active_session_id:
        print(
            "Invalid --resume value. Provide a non-empty session id, or a conversation log with session.id "
            "(or legacy rounds[].session_id)."
        )
        return 2

    if active_session_id:
        print(f"Resume session: {active_session_id}")

    final_status = "no_task"
    exit_code = 1
    worktree_session: dict[str, Any] | None = None
    sla_session_id = str(uuid4())
    session_round_count = 0
    statusline_total_tokens = 0
    statusline_worktree_name = _resolve_statusline_worktree_name(repo_path, worktree_session)
    main_agent_history = ModelHistoryManager(max_messages=30)
    judge_history = ModelHistoryManager(max_messages=40)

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
            print(f"[Worktree] merged by {trigger}: {merge_result.get('merged_branch')}")
            worktree_session = None
            statusline_worktree_name = _resolve_statusline_worktree_name(repo_path, worktree_session)
            _refresh_statusline()
            return
        if merge_result.get("skipped"):
            print(f"[Worktree] merge skipped by {trigger}: {merge_result.get('reason')}")
            return
        print(f"[Worktree] merge failed by {trigger}: {json.dumps(merge_result, ensure_ascii=False)}")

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
            task = next_task_seed if next_task_seed is not None else deps.prompt_task()
            next_task_seed = None
            if task is None:
                if not rounds:
                    print("No task provided.")
                    return 2
                final_status = "stopped_by_user"
                exit_code = 0
                break
            if task.strip() == "/merge":
                _merge_if_requested("/merge")
                continue

            goal = task
            current_task = deps.main_agent_prepare_task(
                client=client,
                manager_model=manager_model,
                user_task=task,
                goal=goal,
                history_manager=main_agent_history,
            )
            session_round_count = 0
            final_status = "max_rounds_reached"
            exit_code = 1
            print(f"[Main Agent] task for codex:\n{current_task}")

            try:
                while True:
                    if session_round_count >= args.max_rounds:
                        break
                    session_round_count += 1
                    round_number = session_round_count
                    print(f"\n[Round {round_number}] task: {current_task}")
                    codex_result = deps.run_codex_exec(
                        task=current_task,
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
                    round_session_id = _normalize_session_id(codex_result.get("session_id")) or active_session_id
                    if round_session_id:
                        active_session_id = round_session_id
                    statusline_worktree_name = _resolve_statusline_worktree_name(repo_path, worktree_session)
                    statusline_total_tokens += _extract_total_tokens(codex_result.get("token_usage"))
                    _refresh_statusline()
                    print(f"[Round {round_number}] codex returncode: {codex_result['returncode']}")
                    if codex_result["final_message"]:
                        print(f"[Round {round_number}] codex final:\n{codex_result['final_message']}")
                    elif codex_result["stderr"]:
                        print(
                            f"[Round {round_number}] codex stderr tail:\n"
                            + "\n".join(codex_result["stderr"].splitlines()[-20:])
                        )
                    activity_summary = codex_result.get("activity_summary") or deps.freeze_activity_summary(deps.new_activity_summary())
                    print(f"[Round {round_number}] codex actions: {deps.format_activity_summary(activity_summary)}")
                    print(f"[Round {round_number}] codex tokens: {deps.format_token_usage(codex_result.get('token_usage'))}")

                    decision = deps.judge_next_step(
                        client=client,
                        judge_model=judge_model,
                        goal=goal,
                        last_task=current_task,
                        codex_result=codex_result,
                        history_manager=judge_history,
                    )
                    print(f"[Round {round_number}] judge: {json.dumps(decision, ensure_ascii=False)}")

                    round_record = {
                        "round": round_number,
                        "task": current_task,
                        "codex_returncode": codex_result["returncode"],
                        "session_id": round_session_id,
                        "session_id_missing": round_session_id is None,
                        "codex_token_usage": codex_result.get("token_usage"),
                        "codex_activity_summary": activity_summary,
                        "codex_final_message": codex_result["final_message"],
                        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
                        "judge_decision": decision,
                        "judge_user_prompt": (
                            decision.get("user_prompt")
                            if isinstance(decision.get("user_prompt"), str)
                            else (
                                decision.get("prompt")
                                if isinstance(decision.get("prompt"), str)
                                else ""
                            )
                        ).strip(),
                        "messages": deps.build_round_messages(current_task, codex_result, decision),
                    }
                    rounds.append(round_record)

                    if bool(decision.get("allow_merge")):
                        _merge_if_requested("allow_merge")

                    if decision["done"]:
                        while True:
                            next_goal = deps.prompt_next_task_after_done()
                            if next_goal is None:
                                final_status = "done"
                                exit_code = 0
                                break
                            if next_goal.strip() == "/merge":
                                _merge_if_requested("/merge")
                                continue
                            goal = next_goal
                            current_task = deps.main_agent_prepare_task(
                                client=client,
                                manager_model=manager_model,
                                user_task=next_goal,
                                goal=goal,
                                history_manager=main_agent_history,
                            )
                            print(f"[Main Agent] task for codex:\n{current_task}")
                            break
                        if final_status == "done":
                            break
                        continue

                    next_task = decision.get("next_task", "").strip()
                    if not next_task:
                        print("\nStop: judge did not provide next_task.")
                        final_status = "missing_next_task"
                        exit_code = 1
                        break
                    current_task = next_task
            except KeyboardInterrupt:
                deps.append_prompt_history("task", deps.task_cancelled_history_entry)
                print("\nLoop interrupted by Ctrl+C. Returning to task prompt.")
                session_round_count = 0
                continue

            if final_status == "max_rounds_reached":
                print("\nStop: reached max rounds.")
            session_round_count = 0

            break
    finally:
        deps.clear_prompt_statusline()

    created_at = datetime.now(timezone.utc).isoformat()
    token_usage_total = deps.summarize_token_usage(rounds)
    latest_session_id = _resolve_latest_session_id(active_session_id, rounds)
    presentation_view = deps.build_conversation_view(
        created_at=created_at,
        repo_path=str(repo_path),
        goal=goal,
        status=final_status,
        codex_session_id=latest_session_id,
        sla_session_id=sla_session_id,
        max_rounds=args.max_rounds,
        codex_token_usage_total=token_usage_total,
        rounds=rounds,
    )

    session_payload = Session(
        session_id=latest_session_id,
        user_id=None,
        entries=_build_session_entries(rounds),
        created_at=created_at,
        updated_at=created_at,
        status=final_status,
        metadata={
            "round_count": len(rounds),
            "codex_token_usage_total": token_usage_total,
        },
    )
    session_payload_json = session_payload.model_dump(mode="json", exclude_none=True)
    session_payload_python = session_payload.model_dump(mode="python", exclude_none=True)
    conversation_payload = {
        "created_at": created_at,
        "repo_path": str(repo_path),
        "goal": goal,
        "status": final_status,
        "codex_session_id": latest_session_id,
        "sla_session_id": sla_session_id,
        "max_rounds": args.max_rounds,
        "session": session_payload_json,
        "codex_token_usage_total": token_usage_total,
        "rounds": rounds,
        "presentation": deps.render_web_conversation(presentation_view),
    }
    conversation_log_path = deps.resolve_conversation_log_path(
        path_text=args.conversation_log,
        rounds=rounds,
        session=session_payload_python,
    )
    deps.write_conversation_log(conversation_log_path, conversation_payload)
    print(f"Conversation log written to: {conversation_log_path}")
    print(f"Conversation JSON endpoint (when UI is running): /api/conversation")

    if args.serve_ui:
        deps.serve_conversation_ui(
            path=conversation_log_path,
            host=args.ui_host,
            port=args.ui_port,
            ui_dist_dir=Path(args.ui_dist_dir).resolve() if args.ui_dist_dir else None,
        )

    return exit_code
