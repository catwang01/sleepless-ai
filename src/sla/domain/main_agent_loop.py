from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from sla.domain.agent_render_queue import AgentRenderQueue, RenderToAgentEvent, RenderToAgentEventType
from sla.infrastructure.session_manager import SessionManager
from sla.models.runtime_config import RuntimeConfig
from sla.infrastructure.prompts.prompts import JUDGE_SYSTEM_PROMPT
from sla.services.openai_json_chat import chat_with_json_extraction


def _validate_main_agent_output(payload: Any) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return False, ["[root] expected object"]

    allowed_top = {"to", "message"}
    extras = set(payload) - allowed_top
    if extras:
        errors.append(f"[root] additional properties are not allowed: {sorted(extras)}")

    for required in ("to", "message"):
        if required not in payload:
            errors.append(f"[root] missing required field: {required}")

    to_value = payload.get("to")
    if not isinstance(to_value, str):
        errors.append("[to] expected string")
    elif to_value not in {"user", "subagent"}:
        errors.append("[to] must be one of: user, subagent")

    message_value = payload.get("message")
    if not isinstance(message_value, str):
        errors.append("[message] expected string")
    elif not message_value.strip():
        errors.append("[message] must be non-empty")

    return len(errors) == 0, errors


def fallback_output_for_message(message: str) -> dict[str, Any]:
    text = (message or "").strip()
    if not text:
        return {
            "to": "user",
            "message": "请输入具体任务。",
        }

    return {
        "to": "subagent",
        "message": text,
    }


def judge_next_step(
    client: Any,
    judge_model: str,
    goal: str,
    last_task: str,
    codex_result: dict[str, Any],
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
    user_history: list[dict[str, str]] | None = None,
    agents_system_prompt: str | None = None,
) -> dict[str, Any]:
    user_payload = {
        "goal": goal,
        "last_task": last_task,
        "codex_returncode": codex_result["returncode"],
        "codex_final_message": codex_result["final_message"],
        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
    }
    user_content = json.dumps(user_payload, ensure_ascii=False)
    messages: list[dict[str, str]] = []
    if isinstance(agents_system_prompt, str) and agents_system_prompt.strip():
        messages.append({"role": "system", "content": agents_system_prompt.strip()})
    if user_history:
        messages.extend(user_history[-session_limit:])
    messages.append({"role": "user", "content": user_content})
    messages.append({"role": "assistant", "content": JUDGE_SYSTEM_PROMPT})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=judge_model,
            response_format={"type": "json_object"},
            messages=messages,
        )
        payload = chat_result.get("data")
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).exception("Judge request failed")
        print(f"[Judge] request failed: {type(exc).__name__}: {exc}")
        return {
            "done": False,
            "next_task": "Continue from previous result, fix any blocking errors, and report concrete progress.",
            "reason": f"judge_request_failed: {exc}",
            "allow_merge": False,
            "user_prompt": "Judge request failed. Continue with concrete progress and report blockers.",
        }
    data = payload if isinstance(payload, dict) else {}

    if not isinstance(data.get("done"), bool):
        data["done"] = False
    if not isinstance(data.get("next_task"), str):
        data["next_task"] = "Continue from previous result, fix issues, and move toward finishing the original goal."
    if not isinstance(data.get("reason"), str):
        data["reason"] = "judge_returned_non_json_or_empty"
    if not isinstance(data.get("allow_merge"), bool):
        data["allow_merge"] = False
    if not isinstance(data.get("user_prompt"), str) or not data["user_prompt"].strip():
        if data["done"]:
            data["user_prompt"] = "Task appears complete with no further meaningful action."
        else:
            data["user_prompt"] = f"Continue with next step: {data['next_task']}"
    if session_manager is not None:
        session_manager.add_messages(
            [
                {"role": "user", "content": user_content},
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
            ]
        )
    return data


def build_round_messages(message: str, codex_result: dict[str, Any], decision: dict[str, Any]) -> list[dict[str, Any]]:
    codex_content = codex_result.get("final_message") or "\n".join(str(codex_result.get("stderr", "")).splitlines()[-20:])
    messages = [
        {"role": "user", "content": message},
        {"role": "main agent", "content": codex_content or "[empty]"},
        {"role": "main agent", "content": json.dumps(decision, ensure_ascii=False)},
    ]
    judge_user_prompt = ""
    value = decision.get("user_prompt")
    if isinstance(value, str) and value.strip():
        judge_user_prompt = value.strip()
    if judge_user_prompt:
        messages.append({"role": "judge", "content": judge_user_prompt})
    return messages


class MainAgentLoop:
    def __init__(
        self,
        *,
        client: Any,
        manager_model: str,
        system_prompt: str,
        agents_system_prompt: str | None = None,
        session_manager: SessionManager | None = None,
        codex_session_manager: SessionManager | None = None,
        judge_model: str | None = None,
        judge_next_step: Any | None = None,
        judge_session_manager: SessionManager | None = None,
        runtime_config: RuntimeConfig | None = None,
        session_limit: int = 8,
        codex_session_limit: int = 8,
        logger: logging.Logger | None = None,
    ) -> None:
        self.client = client
        self.manager_model = manager_model
        self.system_prompt = system_prompt
        self.agents_system_prompt = agents_system_prompt
        self.user_session_manager = session_manager or SessionManager(max_messages=30)
        self.codex_session_manager = codex_session_manager or SessionManager(max_messages=30)
        self.judge_model = judge_model or manager_model
        self._judge_next_step = judge_next_step
        self.judge_session_manager = judge_session_manager or SessionManager(max_messages=40)
        self.runtime_config = runtime_config
        self.session_limit = session_limit
        self.codex_session_limit = codex_session_limit
        self.logger = logger or logging.getLogger(__name__)
        self.goal: str = ""
        self.current_message: str = ""
        self.current_plan: dict[str, Any] = fallback_output_for_message("")

    def _build_main_agent_output(self, *, user_message: str, goal: str | None = None) -> dict[str, Any]:
        resolved_goal = goal if isinstance(goal, str) and goal.strip() else user_message
        self.goal = resolved_goal
        user_content = user_message
        messages: list[dict[str, str]] = []
        if isinstance(self.agents_system_prompt, str) and self.agents_system_prompt.strip():
            messages.append({"role": "system", "content": self.agents_system_prompt.strip()})
        messages.extend(self.user_session_manager.get_recent(self.session_limit))
        messages.append({"role": "user", "content": user_content})
        resolved_system_prompt = self.system_prompt.replace("{user_input}", user_content)
        messages.append({"role": "assistant", "content": resolved_system_prompt})
        try:
            chat_result = chat_with_json_extraction(
                client=self.client,
                model=self.manager_model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0,
            )
            candidate: Any = chat_result.get("data")

            if isinstance(candidate, dict):
                is_valid, errors = _validate_main_agent_output(candidate)
                if is_valid:
                    result = candidate
                else:
                    result = fallback_output_for_message(user_message)
                    result["error"] = "; ".join(errors)
            else:
                result = fallback_output_for_message(user_message)
        except Exception:
            self.logger.exception("Main agent message rewrite failed, fallback to user message")
            result = fallback_output_for_message(user_message)

        content = str(result.get("message") or user_message)
        self.current_plan = result
        self.current_message = content
        return result

    def explain_user_message_plan(self, *, user_message: str, goal: str | None = None) -> dict[str, Any]:
        return self._build_main_agent_output(user_message=user_message, goal=goal)

    def set_current_message(self, message: str) -> None:
        self.current_message = message

    def record_codex_exchange(self, *, codex_task: str, codex_result: dict[str, Any]) -> None:
        normalized_task = (codex_task or "").strip()
        output = ""
        final_message = codex_result.get("final_message")
        if isinstance(final_message, str) and final_message.strip():
            output = final_message.strip()
        else:
            stderr = codex_result.get("stderr")
            if isinstance(stderr, str) and stderr.strip():
                output = "\n".join(stderr.splitlines()[-20:]).strip()
        if not output:
            output = "[no-codex-output]"
        recent = self.codex_session_manager.get_recent(1)
        has_task_as_last_user_message = bool(
            normalized_task
            and recent
            and recent[-1].get("role") == "user"
            and recent[-1].get("content") == normalized_task
        )
        if not has_task_as_last_user_message and normalized_task:
            self.codex_session_manager.add_message(role="user", content=normalized_task)
        self.codex_session_manager.add_message(role="assistant", content=output)

    def record_subagent_instruction(self, message: str) -> None:
        normalized = (message or "").strip()
        if not normalized:
            return
        self.codex_session_manager.add_message(role="user", content=normalized)

    def evaluate_next_step(self, *, goal: str, last_task: str, codex_result: dict[str, Any]) -> dict[str, Any]:
        if not callable(self._judge_next_step):
            return {
                "done": False,
                "next_task": "Continue from previous result, fix issues, and move toward finishing the original goal.",
                "reason": "main_agent_missing_judge",
                "allow_merge": False,
                "user_prompt": "Continue with concrete progress and report blockers.",
            }
        return self._judge_next_step(
            client=self.client,
            judge_model=self.judge_model,
            goal=goal,
            last_task=last_task,
            codex_result=codex_result,
            session_manager=self.judge_session_manager,
            user_history=self.user_session_manager.get_recent(self.session_limit),
            agents_system_prompt=self.agents_system_prompt,
        )

    @staticmethod
    def extract_user_prompt(decision: dict[str, Any]) -> str:
        value = decision.get("user_prompt")
        if isinstance(value, str):
            return value.strip()
        return ""

    def record_user_visible_message(self, message: str) -> None:
        normalized = (message or "").strip()
        if not normalized:
            return
        self.user_session_manager.add_messages([{"role": "assistant", "content": normalized}])

    def get_user_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.user_session_manager.get_recent(count if count is not None else self.session_limit)

    def get_codex_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.codex_session_manager.get_recent(count if count is not None else self.codex_session_limit)


class AgentLoopRunnerPort(Protocol):
    task_cancelled_history_entry: str

    def request_input(self, kind: str) -> str | None: ...

    def run_codex_exec(self, **kwargs: Any) -> dict[str, Any]: ...

    def merge_codex_worktree(self, **kwargs: Any) -> dict[str, Any]: ...

    def freeze_activity_summary(self, value: Any) -> Any: ...

    def new_activity_summary(self) -> Any: ...

    def format_activity_summary(self, value: Any) -> str: ...

    def format_token_usage(self, value: Any) -> str: ...

    def build_round_messages(
        self,
        message: str,
        codex_result: dict[str, Any],
        decision: dict[str, Any],
    ) -> list[dict[str, Any]]: ...

    def resolve_conversation_log_path(self, **kwargs: Any) -> Path: ...

    def write_conversation_log(self, path: Path, payload: dict[str, Any]) -> None: ...

    def append_prompt_history(self, prompt_type: str, entry: str) -> None: ...


class AgentLoopRunnerCallbacks:
    def __init__(
        self,
        *,
        request_input: Any,
        run_codex_exec: Any,
        merge_codex_worktree: Any,
        freeze_activity_summary: Any,
        new_activity_summary: Any,
        format_activity_summary: Any,
        format_token_usage: Any,
        build_round_messages: Any,
        resolve_conversation_log_path: Any,
        write_conversation_log: Any,
        append_prompt_history: Any,
        task_cancelled_history_entry: str,
    ) -> None:
        self._request_input = request_input
        self._run_codex_exec = run_codex_exec
        self._merge_codex_worktree = merge_codex_worktree
        self._freeze_activity_summary = freeze_activity_summary
        self._new_activity_summary = new_activity_summary
        self._format_activity_summary = format_activity_summary
        self._format_token_usage = format_token_usage
        self._build_round_messages = build_round_messages
        self._resolve_conversation_log_path = resolve_conversation_log_path
        self._write_conversation_log = write_conversation_log
        self._append_prompt_history = append_prompt_history
        self.task_cancelled_history_entry = task_cancelled_history_entry

    def request_input(self, kind: str) -> str | None:
        return self._request_input(kind)

    def run_codex_exec(self, **kwargs: Any) -> dict[str, Any]:
        return self._run_codex_exec(**kwargs)

    def merge_codex_worktree(self, **kwargs: Any) -> dict[str, Any]:
        return self._merge_codex_worktree(**kwargs)

    def freeze_activity_summary(self, value: Any) -> Any:
        return self._freeze_activity_summary(value)

    def new_activity_summary(self) -> Any:
        return self._new_activity_summary()

    def format_activity_summary(self, value: Any) -> str:
        return self._format_activity_summary(value)

    def format_token_usage(self, value: Any) -> str:
        return self._format_token_usage(value)

    def build_round_messages(
        self,
        message: str,
        codex_result: dict[str, Any],
        decision: dict[str, Any],
    ) -> list[dict[str, Any]]:
        return self._build_round_messages(message, codex_result, decision)

    def resolve_conversation_log_path(self, **kwargs: Any) -> Path:
        return Path(self._resolve_conversation_log_path(**kwargs))

    def write_conversation_log(self, path: Path, payload: dict[str, Any]) -> None:
        self._write_conversation_log(path, payload)

    def append_prompt_history(self, prompt_type: str, entry: str) -> None:
        self._append_prompt_history(prompt_type, entry)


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


class AgentLoopRuntimeContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    repo_path: Path
    codex_bin: str
    codex_model: str | None
    skip_git_repo_check: bool
    full_auto: bool
    use_git_worktree: bool
    proxy_env: dict[str, str]
    clear_proxy_env: bool
    codex_timeout_seconds: int
    max_rounds: int
    conversation_log_arg: str
    commit_message_model: str | None
    commit_message_api_key: str | None
    commit_message_base_url: str | None
    sla_session_id: str
    created_at: str
    conversation_log_path: Path
    conversation_session: SessionManager
    active_session_id: str | None
    worktree_session: dict[str, Any] | None


class AgentLoopState(BaseModel):
    goal: str = ""
    current_message: str = ""
    final_status: str = "no_task"
    exit_code: int = 1
    session_round_count: int = 0
    statusline_total_tokens: int = 0
    repeated_message_count: int = 0
    previous_message: str = ""
    had_user_response: bool = False


class AgentLoopRunner:
    def __init__(
        self,
        *,
        main_agent_loop: MainAgentLoop,
        queues: AgentRenderQueue,
        port: "AgentLoopRunnerPort",
    ) -> None:
        self.main_agent_loop = main_agent_loop
        self.queues = queues

        # Keep local bindings to reduce call-site churn and preserve current behavior.
        self.request_input = port.request_input
        self.run_codex_exec = port.run_codex_exec
        self.merge_codex_worktree = port.merge_codex_worktree
        self.freeze_activity_summary = port.freeze_activity_summary
        self.new_activity_summary = port.new_activity_summary
        self.format_activity_summary = port.format_activity_summary
        self.format_token_usage = port.format_token_usage
        self.build_round_messages = port.build_round_messages
        self.resolve_conversation_log_path = port.resolve_conversation_log_path
        self.write_conversation_log = port.write_conversation_log
        self.append_prompt_history = port.append_prompt_history
        self.task_cancelled_history_entry = port.task_cancelled_history_entry

    def emit_event(self, event: str, payload: dict[str, Any] | None = None) -> None:
        self.queues.emit_event(event=event, payload=payload)

    @staticmethod
    def _extract_next_message(decision: dict[str, Any]) -> str:
        next_message_value = decision.get("next_message")
        if isinstance(next_message_value, str) and next_message_value.strip():
            return next_message_value.strip()
        next_task_value = decision.get("next_task")
        if isinstance(next_task_value, str) and next_task_value.strip():
            return next_task_value.strip()
        return ""

    def _resolve_plan_message(self, *, user_message: str, goal: str) -> tuple[str, str]:
        main_plan = self.main_agent_loop.explain_user_message_plan(user_message=user_message, goal=goal)
        route_raw = main_plan.get("to")
        route_value = route_raw if route_raw in {"user", "subagent"} else "user"
        content_raw = main_plan.get("message")
        current_message = content_raw if isinstance(content_raw, str) and content_raw.strip() else user_message
        return route_value, current_message

    def _emit_routed_message(self, *, route_value: str, message: str) -> bool:
        if route_value == "user":
            self.emit_event("plain_text", {"text": f"main agent> {message}"})
            return True
        self.main_agent_loop.record_subagent_instruction(message)
        self.emit_event("main_agent_message", {"message": message})
        return False

    def _emit_codex_result_events(self, *, round_number: int, codex_result: dict[str, Any]) -> None:
        self.emit_event(
            "round_codex_returncode",
            {"round": round_number, "returncode": codex_result["returncode"]},
        )
        if codex_result["final_message"]:
            self.emit_event(
                "round_codex_final",
                {"round": round_number, "final": codex_result["final_message"]},
            )
            return
        if codex_result["stderr"]:
            self.emit_event(
                "round_codex_stderr_tail",
                {
                    "round": round_number,
                    "stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
                },
            )

    def _record_judge_user_prompt_for_user(self, prompt: str) -> None:
        normalized = prompt.strip()
        if not normalized:
            return
        self.main_agent_loop.record_user_visible_message(normalized)

    def _sync_log_path(
        self,
        *,
        conversation_session: SessionManager,
        conversation_log_arg: str,
        sla_session_id: str,
        conversation_log_path: Path,
        flush_on_change: bool,
    ) -> Path:
        resolved = conversation_session.sync_conversation_log_path(
            path_text=conversation_log_arg,
            resolve_conversation_log_path=self.resolve_conversation_log_path,
            session_id=sla_session_id,
        )
        if resolved != conversation_log_path and flush_on_change:
            conversation_session.flush()
        return resolved

    def _push_render_input(self, raw: str | None) -> None:
        if raw is None:
            self.queues.push(RenderToAgentEvent.exit())
            return
        normalized = raw.strip()
        while normalized.endswith((";", "；")):
            normalized = normalized[:-1].rstrip()
        if normalized == "/merge":
            self.queues.push(RenderToAgentEvent.merge())
            return
        self.queues.push(RenderToAgentEvent.task(raw))

    def _request_render_message(self, kind: str, seed: str | None = None) -> RenderToAgentEvent:
        self.emit_event("request_input", {"kind": kind})
        raw = seed if seed is not None else self.request_input(kind)
        self._push_render_input(raw)
        return self.queues.pop_render_to_agent()

    def _load_context(
        self,
        *,
        active_session_id: str | None,
        initial_worktree_session: dict[str, Any] | None,
    ) -> tuple[AgentLoopRuntimeContext, AgentLoopState]:
        """Initialize runner context/state and bootstrap conversation logging/session metadata."""
        runtime = self.main_agent_loop.runtime_config
        if runtime is None:
            raise ValueError("MainAgentLoop.runtime_config is required for AgentLoopRunner")
        repo_path = Path(runtime.repo_path)
        conversation_log_path = Path(runtime.conversation_log).resolve()
        conversation_session = SessionManager(
            max_messages=1,
            auto_flush=True,
            write_conversation_log=self.write_conversation_log,
        )
        context = AgentLoopRuntimeContext(
            repo_path=repo_path,
            codex_bin=runtime.codex_bin,
            codex_model=runtime.codex_model,
            skip_git_repo_check=runtime.skip_git_repo_check,
            full_auto=runtime.full_auto,
            use_git_worktree=runtime.use_git_worktree,
            proxy_env=runtime.proxy_env,
            clear_proxy_env=runtime.clear_proxy_env,
            codex_timeout_seconds=runtime.codex_timeout_seconds,
            max_rounds=runtime.max_rounds,
            conversation_log_arg=runtime.conversation_log,
            commit_message_model=runtime.commit_message_model,
            commit_message_api_key=runtime.api_key,
            commit_message_base_url=runtime.base_url,
            sla_session_id=str(uuid4()),
            created_at=datetime.now(timezone.utc).isoformat(),
            conversation_log_path=conversation_log_path,
            conversation_session=conversation_session,
            active_session_id=active_session_id,
            worktree_session=initial_worktree_session,
        )
        state = AgentLoopState()

        conversation_session.start_conversation(
            repo_path=str(repo_path),
            goal=state.goal,
            status="running",
            codex_session_id=context.active_session_id,
            sla_session_id=context.sla_session_id,
            max_rounds=context.max_rounds,
            created_at=context.created_at,
            worktree_session=context.worktree_session,
        )
        context.conversation_log_path = conversation_session.sync_conversation_log_path(
            path_text=context.conversation_log_arg,
            resolve_conversation_log_path=self.resolve_conversation_log_path,
            session_id=context.sla_session_id,
        )
        conversation_session.flush()
        self.emit_event(
            "statusline_update",
            {
                "worktree_session": context.worktree_session,
                "total_tokens": state.statusline_total_tokens,
            },
        )
        return context, state

    def _build_system_prompt(self, *, user_message: str, goal: str) -> tuple[str, str]:
        """Resolve routed user message and normalized task prompt for the loop."""
        return self._resolve_plan_message(user_message=user_message, goal=goal)

    def _merge_worktree_and_emit(self, *, context: AgentLoopRuntimeContext, state: AgentLoopState, trigger: str) -> None:
        merge_result = self.merge_codex_worktree(
            base_repo_path=context.repo_path,
            worktree_session=context.worktree_session,
        )
        if merge_result.get("merged"):
            self.emit_event(
                "worktree_merged",
                {"trigger": trigger, "merged_branch": merge_result.get("merged_branch")},
            )
            context.worktree_session = None
            context.conversation_session.set_worktree_session(None)
            self.emit_event(
                "statusline_update",
                {
                    "worktree_session": context.worktree_session,
                    "total_tokens": state.statusline_total_tokens,
                },
            )
            return
        if merge_result.get("skipped"):
            self.emit_event(
                "worktree_merge_skipped",
                {"trigger": trigger, "reason": merge_result.get("reason")},
            )
            return
        self.emit_event(
            "worktree_merge_failed",
            {"trigger": trigger, "detail": json.dumps(merge_result, ensure_ascii=False)},
        )

    def _handle_user_message(
        self,
        *,
        incoming: RenderToAgentEvent,
        context: AgentLoopRuntimeContext,
        state: AgentLoopState,
    ) -> tuple[str, str | None, dict[str, Any] | None]:
        """Handle user/render event, including exit/merge commands and next task routing."""
        if incoming.type is RenderToAgentEventType.EXIT:
            if not context.conversation_session.has_rounds() and not state.had_user_response:
                self.emit_event("plain_text", {"text": "No message provided."})
                return "return", None, {
                    "exit_code": 2,
                    "conversation_log_path": str(context.conversation_log_path),
                    "latest_session_id": context.active_session_id,
                }
            state.final_status = "stopped_by_user"
            state.exit_code = 0
            return "stop", None, None
        if incoming.type is RenderToAgentEventType.MERGE:
            self._merge_worktree_and_emit(context=context, state=state, trigger="/merge")
            return "continue", None, None

        user_message = incoming.data.get("text") if isinstance(incoming.data.get("text"), str) else ""
        state.goal = user_message
        route_value, state.current_message = self._build_system_prompt(user_message=user_message, goal=state.goal)
        state.session_round_count = 0
        state.final_status = "max_rounds_reached"
        state.exit_code = 1
        state.repeated_message_count = 1
        state.previous_message = state.current_message
        if self._emit_routed_message(route_value=route_value, message=state.current_message):
            state.had_user_response = True
            return "continue", None, None
        return "task", state.current_message, None

    def _execute_tool_calls(
        self,
        *,
        context: AgentLoopRuntimeContext,
        state: AgentLoopState,
        round_number: int,
    ) -> dict[str, Any]:
        """Run codex execution, sync session/worktree state, and evaluate next-step decision."""
        codex_result = self.run_codex_exec(
            task=state.current_message,
            repo_path=context.repo_path,
            codex_bin=context.codex_bin,
            codex_model=context.codex_model,
            skip_git_repo_check=context.skip_git_repo_check,
            full_auto=context.full_auto,
            proxy_env=context.proxy_env,
            clear_proxy_env=context.clear_proxy_env,
            use_git_worktree=context.use_git_worktree,
            timeout_seconds=context.codex_timeout_seconds,
            commit_message_api_key=context.commit_message_api_key,
            commit_message_base_url=context.commit_message_base_url,
            commit_message_model=context.commit_message_model,
            resume_session_id=context.active_session_id,
            worktree_session=context.worktree_session,
        )

        if isinstance(codex_result.get("worktree_session"), dict):
            context.worktree_session = codex_result["worktree_session"]
            context.conversation_session.set_worktree_session(context.worktree_session)
        round_session_id = SessionManager.normalize_session_id(codex_result.get("session_id")) or context.active_session_id
        if round_session_id:
            context.active_session_id = round_session_id

        state.statusline_total_tokens += _extract_total_tokens(codex_result.get("token_usage"))
        self.emit_event(
            "statusline_update",
            {
                "worktree_session": context.worktree_session,
                "total_tokens": state.statusline_total_tokens,
            },
        )

        decision = self._stream_response(
            round_number=round_number,
            codex_result=codex_result,
            message=state.current_message,
        )
        activity_summary = codex_result.get("activity_summary") or self.freeze_activity_summary(self.new_activity_summary())
        judge_user_prompt = self.main_agent_loop.extract_user_prompt(decision)
        return {
            "codex_result": codex_result,
            "decision": decision,
            "round_session_id": round_session_id,
            "activity_summary": activity_summary,
            "judge_user_prompt": judge_user_prompt,
        }

    def _stream_response(self, *, round_number: int, codex_result: dict[str, Any], message: str) -> dict[str, Any]:
        """Emit round events, record exchange, and compute judge decision payload."""
        self._emit_codex_result_events(round_number=round_number, codex_result=codex_result)
        self.main_agent_loop.record_codex_exchange(codex_task=message, codex_result=codex_result)
        activity_summary = codex_result.get("activity_summary") or self.freeze_activity_summary(self.new_activity_summary())
        self.emit_event(
            "round_codex_actions",
            {"round": round_number, "summary": self.format_activity_summary(activity_summary)},
        )
        self.emit_event(
            "round_codex_tokens",
            {"round": round_number, "summary": self.format_token_usage(codex_result.get("token_usage"))},
        )
        decision = self.main_agent_loop.evaluate_next_step(
            goal=self.main_agent_loop.goal,
            last_task=message,
            codex_result=codex_result,
        )
        self.emit_event(
            "round_judge",
            {"round": round_number, "decision": json.dumps(decision, ensure_ascii=False)},
        )
        return decision

    def _save_context(self, *, context: AgentLoopRuntimeContext, state: AgentLoopState) -> dict[str, Any]:
        """Finalize conversation/session state and return the loop result envelope."""
        latest_session_id = context.conversation_session.resolve_latest_session_id(context.active_session_id)
        context.conversation_session.update_conversation(
            goal=state.goal,
            status=state.final_status,
            codex_session_id=latest_session_id,
        )
        resolved_final_path = self._sync_log_path(
            conversation_session=context.conversation_session,
            conversation_log_arg=context.conversation_log_arg,
            sla_session_id=context.sla_session_id,
            conversation_log_path=context.conversation_log_path,
            flush_on_change=False,
        )
        if resolved_final_path != context.conversation_log_path:
            context.conversation_log_path = resolved_final_path
        context.conversation_session.flush()
        self.emit_event("conversation_log_written", {"path": str(context.conversation_log_path)})
        self.emit_event("conversation_json_endpoint", {})
        return {
            "exit_code": state.exit_code,
            "conversation_log_path": str(context.conversation_log_path),
            "latest_session_id": latest_session_id,
            "worktree_session": context.worktree_session,
        }

    def _record_round_and_sync(
        self,
        *,
        context: AgentLoopRuntimeContext,
        state: AgentLoopState,
        round_number: int,
        codex_result: dict[str, Any],
        decision: dict[str, Any],
        round_session_id: str | None,
        activity_summary: Any,
        judge_user_prompt: str,
    ) -> None:
        round_record = {
            "round": round_number,
            "message": state.current_message,
            "task": state.current_message,
            "codex_returncode": codex_result["returncode"],
            "session_id": round_session_id,
            "session_id_missing": round_session_id is None,
            "codex_token_usage": codex_result.get("token_usage"),
            "codex_activity_summary": activity_summary,
            "codex_final_message": codex_result["final_message"],
            "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
            "judge_decision": decision,
            "judge_user_prompt": judge_user_prompt,
            "worktree_session": context.worktree_session,
            "messages": self.build_round_messages(state.current_message, codex_result, decision),
        }
        running_session_id = context.conversation_session.resolve_latest_session_id(context.active_session_id)
        if round_session_id and not running_session_id:
            running_session_id = round_session_id
        context.conversation_session.record_round(
            round_record,
            goal=state.goal,
            status="running",
            codex_session_id=running_session_id,
        )
        resolved_running_path = self._sync_log_path(
            conversation_session=context.conversation_session,
            conversation_log_arg=context.conversation_log_arg,
            sla_session_id=context.sla_session_id,
            conversation_log_path=context.conversation_log_path,
            flush_on_change=True,
        )
        if resolved_running_path != context.conversation_log_path:
            context.conversation_log_path = resolved_running_path

    def _handle_done_followup(self, *, context: AgentLoopRuntimeContext, state: AgentLoopState, judge_user_prompt: str) -> bool:
        if judge_user_prompt:
            self._record_judge_user_prompt_for_user(judge_user_prompt)
            self.emit_event("judge_user_prompt", {"prompt": judge_user_prompt})
        while True:
            follow_up = self._request_render_message("next_task_after_done")
            if follow_up.type is RenderToAgentEventType.EXIT:
                state.final_status = "done"
                state.exit_code = 0
                return True
            if follow_up.type is RenderToAgentEventType.MERGE:
                self._merge_worktree_and_emit(context=context, state=state, trigger="/merge")
                continue
            state.session_round_count = 0
            next_goal = follow_up.data.get("text") if isinstance(follow_up.data.get("text"), str) else ""
            state.goal = next_goal
            route_value, state.current_message = self._build_system_prompt(user_message=next_goal, goal=state.goal)
            if self._emit_routed_message(route_value=route_value, message=state.current_message):
                state.had_user_response = True
                continue
            return False

    def _advance_next_message(self, *, state: AgentLoopState, decision: dict[str, Any]) -> tuple[bool, bool]:
        next_message = self._extract_next_message(decision)
        if not next_message:
            self.emit_event("plain_text", {"text": "\nStop: judge did not provide next_message/next_task."})
            state.final_status = "missing_next_task"
            state.exit_code = 1
            return False, True

        route_value, state.current_message = self._build_system_prompt(user_message=next_message, goal=state.goal)
        if state.current_message == state.previous_message:
            state.repeated_message_count += 1
        else:
            state.repeated_message_count = 1
        state.previous_message = state.current_message
        if state.repeated_message_count >= 3:
            self.emit_event("plain_text", {"text": "\nStop: detected repeated main-agent output loop."})
            state.final_status = "detected_loop"
            state.exit_code = 1
            return False, True
        if self._emit_routed_message(route_value=route_value, message=state.current_message):
            state.had_user_response = True
            return True, False
        self.main_agent_loop.set_current_message(state.current_message)
        return False, False

    def _execute_task_rounds(self, *, context: AgentLoopRuntimeContext, state: AgentLoopState) -> tuple[bool, bool]:
        return_to_task_prompt = False
        try:
            while True:
                if state.session_round_count >= context.max_rounds:
                    break
                state.session_round_count += 1
                round_number = state.session_round_count
                self.emit_event("round_message", {"round": round_number, "message": state.current_message})

                execution = self._execute_tool_calls(context=context, state=state, round_number=round_number)
                codex_result = execution["codex_result"]
                decision = execution["decision"]
                self._record_round_and_sync(
                    context=context,
                    state=state,
                    round_number=round_number,
                    codex_result=codex_result,
                    decision=decision,
                    round_session_id=execution["round_session_id"],
                    activity_summary=execution["activity_summary"],
                    judge_user_prompt=execution["judge_user_prompt"],
                )

                if decision["done"]:
                    should_stop = self._handle_done_followup(
                        context=context,
                        state=state,
                        judge_user_prompt=execution["judge_user_prompt"],
                    )
                    if should_stop:
                        return False, True
                    continue

                routed_to_user, should_break = self._advance_next_message(state=state, decision=decision)
                if should_break:
                    break
                if routed_to_user:
                    return_to_task_prompt = True
                    break
        except KeyboardInterrupt:
            self.append_prompt_history("task", self.task_cancelled_history_entry)
            self.emit_event("plain_text", {"text": "\nLoop interrupted by Ctrl+C. Returning to task prompt."})
            state.session_round_count = 0
            return True, False

        if state.final_status == "max_rounds_reached":
            self.emit_event("plain_text", {"text": "\nStop: reached max rounds."})
        state.session_round_count = 0
        return return_to_task_prompt, False

    def run(
        self,
        *,
        initial_message_seed: str | None,
        active_session_id: str | None,
        initial_worktree_session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        context, state = self._load_context(
            active_session_id=active_session_id,
            initial_worktree_session=initial_worktree_session,
        )
        next_message_seed = initial_message_seed
        try:
            while True:
                incoming = self._request_render_message("task", next_message_seed)
                next_message_seed = None

                action, _, early_result = self._handle_user_message(
                    incoming=incoming,
                    context=context,
                    state=state,
                )
                if action == "return" and early_result is not None:
                    return early_result
                if action == "stop":
                    break
                if action == "continue":
                    continue

                return_to_task_prompt, should_stop = self._execute_task_rounds(context=context, state=state)
                if should_stop:
                    break
                if return_to_task_prompt:
                    state.session_round_count = 0
                    continue
                break
        finally:
            self.emit_event("statusline_clear", {})
        return self._save_context(context=context, state=state)
