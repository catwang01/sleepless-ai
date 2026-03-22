from __future__ import annotations

import argparse
import shlex
from pathlib import Path
from typing import Any

from sla.domain.agent_loop import AgentLoop
from sla.domain.entities.session import Session, SessionStatus, WorktreeInfo
from sla.domain.main_agent_loop import AgentLoopRunner, MainAgentLoop
from sla.infrastructure.session_manager import SessionManager
from sla.models.runtime_config import RuntimeConfig
from sla.presentation.tui.event_observer import TuiEventObserver
from sla.services.in_memory_agent_render_queue import InMemoryAgentRenderQueue
from sla.services.notification_service import send_desktop_notification


def build_main_agent_system_prompt(*, base_prompt: str, repo_path: Path) -> str:
    candidate = repo_path / ".sla" / "AGENTS.md"
    if not candidate.exists() or not candidate.is_file():
        return base_prompt

    try:
        agents_content = candidate.read_text(encoding="utf-8").strip()
    except OSError:
        return base_prompt

    if not agents_content:
        return base_prompt

    return f"{agents_content}\n\n{base_prompt}"


class DefaultAgentLoop(AgentLoop):
    def __init__(
        self,
        *,
        load_supervisor_config: Any,
        openai_client_factory: Any,
        resolve_resume_session_id: Any,
        resolve_resume_worktree_session: Any,
        session_repository_factory: Any,
        prompt_task: Any,
        run_codex_exec: Any,
        merge_codex_worktree: Any,
        freeze_activity_summary: Any,
        new_activity_summary: Any,
        format_activity_summary: Any,
        format_token_usage: Any,
        main_agent_system_prompt: str,
        judge_next_step: Any,
        build_round_messages: Any,
        prompt_next_task_after_done: Any,
        resolve_conversation_log_path: Any,
        write_conversation_log: Any,
        serve_conversation_ui: Any,
        append_prompt_history: Any,
        set_prompt_statusline: Any,
        clear_prompt_statusline: Any,
        task_cancelled_history_entry: str,
    ) -> None:
        self.load_supervisor_config = load_supervisor_config
        self.openai_client_factory = openai_client_factory
        self.resolve_resume_session_id = resolve_resume_session_id
        self.resolve_resume_worktree_session = resolve_resume_worktree_session
        self.session_repository_factory = session_repository_factory
        self.prompt_task = prompt_task
        self.run_codex_exec = run_codex_exec
        self.merge_codex_worktree = merge_codex_worktree
        self.freeze_activity_summary = freeze_activity_summary
        self.new_activity_summary = new_activity_summary
        self.format_activity_summary = format_activity_summary
        self.format_token_usage = format_token_usage
        self.main_agent_system_prompt = main_agent_system_prompt
        self.judge_next_step = judge_next_step
        self.build_round_messages = build_round_messages
        self.prompt_next_task_after_done = prompt_next_task_after_done
        self.resolve_conversation_log_path = resolve_conversation_log_path
        self.write_conversation_log = write_conversation_log
        self.serve_conversation_ui = serve_conversation_ui
        self.append_prompt_history = append_prompt_history
        self.set_prompt_statusline = set_prompt_statusline
        self.clear_prompt_statusline = clear_prompt_statusline
        self.task_cancelled_history_entry = task_cancelled_history_entry

    def run(self, args: argparse.Namespace) -> int:
        queues = InMemoryAgentRenderQueue()
        runtime: RuntimeConfig | None = None
        active_session_id: str | None = None
        initial_worktree_session: dict[str, Any] | None = None

        def _normalize_worktree_session(value: Any) -> dict[str, Any] | None:
            if not isinstance(value, dict):
                return None
            path_value = value.get("path")
            branch_value = value.get("branch")
            if not isinstance(path_value, str) or not path_value.strip():
                return None
            if not isinstance(branch_value, str) or not branch_value.strip():
                return None
            normalized: dict[str, Any] = {
                "path": path_value.strip(),
                "branch": branch_value.strip(),
            }
            session_id = SessionManager.normalize_session_id(value.get("session_id"))
            if session_id:
                normalized["session_id"] = session_id
            return normalized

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
                self.set_prompt_statusline(
                    _render_statusline(
                        worktree_name,
                        int(payload.get("total_tokens") or 0),
                        active_session_id,
                        "",
                    )
                )
                return None
            if event == "statusline_clear":
                self.clear_prompt_statusline()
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
            if event == "notification_toast":
                round_value = payload.get("round")
                reason = str(payload.get("reason") or "task_completed")
                return f"\n[Toast] Task completed at round {round_value} ({reason})."
            if event == "notification_desktop":
                round_value = payload.get("round")
                reason = str(payload.get("reason") or "task_completed")
                title = "SLA Task Completed"
                message = f"Round {round_value} completed ({reason})."
                sent = send_desktop_notification(title=title, message=message)
                status = "sent" if sent else "skipped"
                return f"[Notification] desktop {status}: {message}"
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

        def _request_input(kind: str) -> str | None:
            if kind == "next_task_after_done":
                return self.prompt_next_task_after_done()
            return self.prompt_task()

        config = self.load_supervisor_config(Path(args.config) if args.config else None)
        runtime = RuntimeConfig.from_config_and_args(
            config=config,
            args=args,
        )
        queues.subscribe(
            TuiEventObserver(
                runtime_provider=lambda: runtime,
                active_session_id_provider=lambda: active_session_id,
                set_prompt_statusline=self.set_prompt_statusline,
                clear_prompt_statusline=self.clear_prompt_statusline,
            )
        )
        session_repository = self.session_repository_factory(runtime.repo_path / ".sla" / "sessions")

        if not runtime.api_key:
            _emit_event("plain_text", {"text": "Missing API key. Provide manager.api_key in config, or --api-key."})
            return 2

        client = self.openai_client_factory(api_key=runtime.api_key, base_url=runtime.base_url)
        next_message_seed = runtime.task.strip() if runtime.task else None
        if runtime.task is not None and not next_message_seed:
            _emit_event("plain_text", {"text": "Empty message."})
            return 2

        active_session_id = SessionManager.normalize_session_id(self.resolve_resume_session_id(runtime.resume))
        initial_worktree_session = _normalize_worktree_session(self.resolve_resume_worktree_session(runtime.resume))
        if initial_worktree_session is None and active_session_id:
            persisted = session_repository.load(active_session_id)
            if persisted is not None and persisted.status is SessionStatus.ACTIVE and persisted.worktree is not None:
                initial_worktree_session = {
                    "path": persisted.worktree.path,
                    "branch": persisted.worktree.branch,
                    "session_id": active_session_id,
                }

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

        system_prompt = build_main_agent_system_prompt(
            base_prompt=self.main_agent_system_prompt,
            repo_path=runtime.repo_path,
        )

        main_agent_loop = MainAgentLoop(
            client=client,
            manager_model=runtime.manager_model,
            system_prompt=system_prompt,
            judge_model=runtime.judge_model,
            judge_next_step=self.judge_next_step,
            runtime_config=runtime,
        )
        runner = AgentLoopRunner(
            main_agent_loop=main_agent_loop,
            queues=queues,
            request_input=_request_input,
            emit_event=_emit_event,
            run_codex_exec=self.run_codex_exec,
            merge_codex_worktree=self.merge_codex_worktree,
            freeze_activity_summary=self.freeze_activity_summary,
            new_activity_summary=self.new_activity_summary,
            format_activity_summary=self.format_activity_summary,
            format_token_usage=self.format_token_usage,
            build_round_messages=self.build_round_messages,
            resolve_conversation_log_path=self.resolve_conversation_log_path,
            write_conversation_log=self.write_conversation_log,
            append_prompt_history=self.append_prompt_history,
            task_cancelled_history_entry=self.task_cancelled_history_entry,
        )

        result = runner.run(
            initial_message_seed=next_message_seed,
            active_session_id=active_session_id,
            initial_worktree_session=initial_worktree_session,
        )

        latest_session_id = SessionManager.normalize_session_id(result.get("latest_session_id")) or active_session_id
        final_worktree_session = _normalize_worktree_session(result.get("worktree_session"))
        if latest_session_id:
            persisted_existing = session_repository.load(latest_session_id)
            created_at = persisted_existing.created_at if persisted_existing is not None else None
            metadata: dict[str, Any] = {}
            if persisted_existing is not None:
                metadata.update(persisted_existing.metadata)
            metadata["repo_path"] = str(runtime.repo_path)
            session_payload: dict[str, Any] = {
                "session_id": latest_session_id,
                "worktree": (
                    WorktreeInfo(
                        path=final_worktree_session["path"],
                        branch=final_worktree_session["branch"],
                    )
                    if final_worktree_session
                    else None
                ),
                "status": SessionStatus.ACTIVE if final_worktree_session else SessionStatus.CLOSED,
                "metadata": metadata,
            }
            if created_at is not None:
                session_payload["created_at"] = created_at
            session_repository.save(Session.model_validate(session_payload))

        conversation_log_path = Path(result["conversation_log_path"]).resolve()
        for line in _build_resume_hints(
            config_path=runtime.config_path,
            session_id=result.get("latest_session_id"),
            conversation_log_path=conversation_log_path,
        ):
            print(line)

        if runtime.serve_ui:
            self.serve_conversation_ui(
                path=conversation_log_path,
                host=runtime.ui_host,
                port=runtime.ui_port,
                ui_dist_dir=runtime.ui_dist_dir,
            )

        return int(result["exit_code"])
