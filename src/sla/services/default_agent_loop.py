from __future__ import annotations

import argparse
import logging
import shlex
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from sla.domain.agent_loop import AgentLoop
from sla.domain.entities.session import Session, SessionStatus, WorktreeInfo
from sla.domain.main_agent_loop import AgentLoopRunner, AgentLoopRunnerCallbacks, MainAgentLoop
from sla.infrastructure.session_manager import SessionManager
from sla.infrastructure.session_store import normalize_worktree_session
from sla.models.runtime_config import RuntimeConfig
from sla.presentation.tui.event_observer import TuiEventObserver
from sla.services.in_memory_agent_render_queue import InMemoryAgentRenderQueue
from sla.services.notification_service import validate_desktop_notification_backend


LOGGER = logging.getLogger(__name__)


class DefaultAgentLoopRuntimeContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    queues: InMemoryAgentRenderQueue
    runtime: RuntimeConfig
    session_repository: Any
    client: Any
    system_prompt: str
    agents_system_prompt: str | None
    next_message_seed: str | None


class DefaultAgentLoopState(BaseModel):
    active_session_id: str | None = None
    initial_worktree_session: dict[str, Any] | None = None


def _load_dot_sla_agents_prompt(*, repo_path: Path) -> str | None:
    candidate = repo_path / ".sla" / "AGENTS.md"
    if not candidate.exists() or not candidate.is_file():
        return None

    try:
        agents_content = candidate.read_text(encoding="utf-8").strip()
    except OSError:
        return None

    if not agents_content:
        return None

    return agents_content


def build_main_agent_system_prompt(*, base_prompt: str, repo_path: Path) -> str:
    del repo_path
    return base_prompt


def load_agents_system_prompt(*, repo_path: Path) -> str | None:
    return _load_dot_sla_agents_prompt(repo_path=repo_path)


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

    def _handle_errors(self, *, queues: InMemoryAgentRenderQueue, message: str) -> int:
        """Emit a user-visible error and return the standard CLI failure code."""
        queues.emit_event("plain_text", {"text": message})
        return 2

    def _prepare_prompt(
        self,
        *,
        args: argparse.Namespace,
    ) -> tuple[DefaultAgentLoopRuntimeContext | None, DefaultAgentLoopState | None, int | None]:
        """Build runtime context/state and perform early input/config validation."""
        queues = InMemoryAgentRenderQueue()
        runtime = RuntimeConfig.from_config_and_args(
            config=self.load_supervisor_config(Path(args.config) if args.config else None),
            args=args,
        )
        state = DefaultAgentLoopState(
            active_session_id=SessionManager.normalize_session_id(self.resolve_resume_session_id(runtime.resume)),
            initial_worktree_session=normalize_worktree_session(self.resolve_resume_worktree_session(runtime.resume)),
        )

        if runtime.notifications_enabled:
            queues.emit_event("plain_text", {"text": f"[Notification] initializing on platform: {sys.platform}"})
            LOGGER.info("Initializing notification backend (platform=%s)", sys.platform)
            backend_error = validate_desktop_notification_backend()
            if backend_error is not None:
                queues.emit_event("plain_text", {"text": f"Notification backend unavailable: {backend_error}"})
                LOGGER.warning("Notification backend unavailable: %s", backend_error)
            else:
                queues.emit_event("plain_text", {"text": "[Notification] backend ready"})
                LOGGER.info("Notification backend ready")
        else:
            LOGGER.info("Notification backend disabled by config")
        queues.subscribe(
            TuiEventObserver(
                runtime_provider=lambda: runtime,
                active_session_id_provider=lambda: state.active_session_id,
                set_prompt_statusline=self.set_prompt_statusline,
                clear_prompt_statusline=self.clear_prompt_statusline,
            )
        )
        session_repository = self.session_repository_factory(runtime.repo_path / ".sla" / "sessions")

        if not runtime.api_key:
            return None, None, self._handle_errors(
                queues=queues,
                message="Missing API key. Provide manager.api_key in config, or --api-key.",
            )

        next_message_seed = runtime.task.strip() if runtime.task else None
        if runtime.task is not None and not next_message_seed:
            return None, None, self._handle_errors(queues=queues, message="Empty message.")

        if state.initial_worktree_session is None and state.active_session_id:
            persisted = session_repository.load(state.active_session_id)
            if persisted is not None and persisted.status is SessionStatus.ACTIVE and persisted.worktree is not None:
                state.initial_worktree_session = {
                    "path": persisted.worktree.path,
                    "branch": persisted.worktree.branch,
                    "session_id": state.active_session_id,
                }

        if runtime.resume and not state.active_session_id:
            return None, None, self._handle_errors(
                queues=queues,
                message="Invalid --resume value. Provide a non-empty session id, or a conversation log with session.id .",
            )

        if state.active_session_id:
            queues.emit_event("plain_text", {"text": f"Resume session: {state.active_session_id}"})

        context = DefaultAgentLoopRuntimeContext(
            queues=queues,
            runtime=runtime,
            session_repository=session_repository,
            client=self.openai_client_factory(api_key=runtime.api_key, base_url=runtime.base_url),
            system_prompt=build_main_agent_system_prompt(
                base_prompt=self.main_agent_system_prompt,
                repo_path=runtime.repo_path,
            ),
            agents_system_prompt=load_agents_system_prompt(repo_path=runtime.repo_path),
            next_message_seed=next_message_seed,
        )
        return context, state, None

    def _call_llm(
        self,
        *,
        context: DefaultAgentLoopRuntimeContext,
        state: DefaultAgentLoopState,
    ) -> dict[str, Any]:
        """Execute the main agent runner with prepared callbacks and runtime state."""
        def request_input(kind: str) -> str | None:
            if kind == "next_task_after_done":
                return self.prompt_next_task_after_done()
            return self.prompt_task()

        main_agent_loop = MainAgentLoop(
            client=context.client,
            manager_model=context.runtime.manager_model,
            system_prompt=context.system_prompt,
            agents_system_prompt=context.agents_system_prompt,
            judge_model=context.runtime.judge_model,
            judge_next_step=self.judge_next_step,
            runtime_config=context.runtime,
        )
        runner = AgentLoopRunner(
            main_agent_loop=main_agent_loop,
            queues=context.queues,
            port=AgentLoopRunnerCallbacks(
                request_input=request_input,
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
            ),
        )
        return runner.run(
            initial_message_seed=context.next_message_seed,
            active_session_id=state.active_session_id,
            initial_worktree_session=state.initial_worktree_session,
        )

    def _process_response(
        self,
        *,
        context: DefaultAgentLoopRuntimeContext,
        state: DefaultAgentLoopState,
        result: dict[str, Any],
    ) -> int:
        """Persist session metadata, print resume hints, and return final exit code."""
        latest_session_id = SessionManager.normalize_session_id(result.get("latest_session_id")) or state.active_session_id
        final_worktree_session = normalize_worktree_session(result.get("worktree_session"))
        if latest_session_id:
            persisted_existing = context.session_repository.load(latest_session_id)
            created_at = persisted_existing.created_at if persisted_existing is not None else None
            metadata: dict[str, Any] = {}
            if persisted_existing is not None:
                metadata.update(persisted_existing.metadata)
            metadata["repo_path"] = str(context.runtime.repo_path)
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
            context.session_repository.save(Session.model_validate(session_payload))

        conversation_log_path = Path(result["conversation_log_path"]).resolve()
        quoted_config = shlex.quote(context.runtime.config_path)
        quoted_log_path = shlex.quote(str(conversation_log_path))
        print("Resume commands:")
        if result.get("latest_session_id"):
            print(f"  sla resume --config {quoted_config} {shlex.quote(result['latest_session_id'])}")
        else:
            print("  session id unavailable in this run (cannot resume by session id)")
        print(f"  sla resume --config {quoted_config} {quoted_log_path}")

        if context.runtime.serve_ui:
            self.serve_conversation_ui(
                path=conversation_log_path,
                host=context.runtime.ui_host,
                port=context.runtime.ui_port,
                ui_dist_dir=context.runtime.ui_dist_dir,
            )

        return int(result["exit_code"])

    def run(self, args: argparse.Namespace) -> int:
        context, state, error_code = self._prepare_prompt(args=args)
        if error_code is not None:
            return error_code
        assert context is not None
        assert state is not None

        result = self._call_llm(context=context, state=state)
        return self._process_response(context=context, state=state, result=result)
