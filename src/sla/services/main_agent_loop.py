from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from .openai_json_chat import chat_with_json_extraction
from .session_manager import SessionManager


JUDGE_SYSTEM_PROMPT = """You are a strict reviewer for a coding worker.
You receive:
1) the original goal
2) the latest worker message
3) the latest worker output

Decide whether the worker should continue.
Return JSON only:
{
  "done": boolean,
  "next_task": string,
  "reason": string,
  "allow_merge": boolean,
  "user_prompt": string
}

Rules:
- done=true only when the goal is achieved with no meaningful next action.
- if done=false, next_message must be concrete and actionable.
- allow_merge=true only when the message goal is completely finished and it is safe and desired to merge worktree changes now.
- user_prompt is a concise natural-language message intended to be shown to the end user.
- do not include markdown.
"""
MAIN_AGENT_SYSTEM_PROMPT = """You are the main planning agent for a coding worker.
Rewrite user intent into one concrete message instruction for the worker.
Requirements:
- keep the original intent and constraints;
- make it directly actionable for coding execution;
- if details are missing, include explicit assumptions to proceed;
- output plain text only, no markdown fences.
"""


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
        args: Any,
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


def judge_next_step(
    client: Any,
    judge_model: str,
    goal: str,
    last_task: str,
    codex_result: dict[str, Any],
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
) -> dict[str, Any]:
    user_payload = {
        "goal": goal,
        "last_task": last_task,
        "codex_returncode": codex_result["returncode"],
        "codex_final_message": codex_result["final_message"],
        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
    }
    user_content = json.dumps(user_payload, ensure_ascii=False)
    messages = [{"role": "system", "content": JUDGE_SYSTEM_PROMPT}]
    if session_manager is not None:
        messages.extend(session_manager.get_recent(session_limit))
    messages.append({"role": "user", "content": user_content})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=judge_model,
            response_format={"type": "json_object"},
            messages=messages,
        )
        resp = chat_result.get("response")
        raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
        content = ""
        if isinstance(chat_result, dict):
            text_value = chat_result.get("text")
            if isinstance(text_value, str) and text_value.strip():
                content = text_value.strip()
            elif "data" in chat_result:
                data_value = chat_result.get("data")
                if isinstance(data_value, (dict, list)):
                    content = json.dumps(data_value, ensure_ascii=False)
                elif data_value is not None:
                    content = str(data_value).strip()
        if not content:
            content = raw_content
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

    data: dict[str, Any]
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(content[start : end + 1])
            except json.JSONDecodeError:
                data = {}
        else:
            data = {}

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


def main_agent_prepare_task(
    client: Any,
    manager_model: str,
    user_task: str,
    goal: str,
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
) -> str:
    payload = {
        "goal": goal,
        "user_task": user_task,
    }
    user_content = json.dumps(payload, ensure_ascii=False)
    messages = [{"role": "system", "content": MAIN_AGENT_SYSTEM_PROMPT}]
    if session_manager is not None:
        messages.extend(session_manager.get_recent(session_limit))
    messages.append({"role": "user", "content": user_content})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=manager_model,
            messages=messages,
            temperature=0,
        )
        resp = chat_result.get("response")
        raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
        rewritten = ""
        if isinstance(chat_result, dict):
            text_value = chat_result.get("text")
            if isinstance(text_value, str) and text_value.strip():
                rewritten = text_value.strip()
            elif "data" in chat_result:
                data_value = chat_result.get("data")
                if isinstance(data_value, (dict, list)):
                    rewritten = json.dumps(data_value, ensure_ascii=False)
                elif data_value is not None:
                    rewritten = str(data_value).strip()
        if not rewritten:
            rewritten = raw_content
        result = rewritten or user_task
        if session_manager is not None:
            session_manager.add_messages(
                [
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": result},
                ]
            )
        return result
    except Exception:
        logging.getLogger(__name__).exception("Main agent task rewrite failed, fallback to user task")
        return user_task


def build_round_messages(message: str, codex_result: dict[str, Any], decision: dict[str, Any]) -> list[dict[str, Any]]:
    codex_content = codex_result.get("final_message") or "\n".join(str(codex_result.get("stderr", "")).splitlines()[-20:])
    messages = [
        {"role": "user", "content": message},
        {"role": "main agent", "content": codex_content or "[empty]"},
        {"role": "main agent", "content": json.dumps(decision, ensure_ascii=False)},
    ]
    judge_user_prompt = ""
    for field in ("user_prompt", "prompt"):
        value = decision.get(field)
        if isinstance(value, str) and value.strip():
            judge_user_prompt = value.strip()
            break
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
        self.user_session_manager = session_manager or SessionManager(max_messages=30)
        # Backward-compatible alias for existing call sites/tests.
        self.session_manager = self.user_session_manager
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

    @staticmethod
    def _extract_visible_text(chat_result: dict[str, Any]) -> str:
        response = chat_result.get("response")
        raw_content = (response.choices[0].message.content or "").strip() if response is not None else ""
        text_value = chat_result.get("text")
        if isinstance(text_value, str) and text_value.strip():
            return text_value.strip()
        if "data" in chat_result:
            data_value = chat_result.get("data")
            if isinstance(data_value, (dict, list)):
                return json.dumps(data_value, ensure_ascii=False)
            if data_value is not None:
                return str(data_value).strip()
        return raw_content

    def explain_user_message(self, *, user_message: str, goal: str | None = None) -> str:
        resolved_goal = goal if isinstance(goal, str) and goal.strip() else user_message
        self.goal = resolved_goal
        payload = {
            "goal": resolved_goal,
            "user_message": user_message,
        }
        user_content = json.dumps(payload, ensure_ascii=False)
        messages = [{"role": "system", "content": self.system_prompt}]
        messages.extend(self.user_session_manager.get_recent(self.session_limit))
        messages.append({"role": "user", "content": user_content})
        try:
            chat_result = chat_with_json_extraction(
                client=self.client,
                model=self.manager_model,
                messages=messages,
                temperature=0,
            )
            rewritten = self._extract_visible_text(chat_result).strip()
            result = rewritten or user_message
            self.user_session_manager.add_messages(
                [
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": result},
                ]
            )
            self.current_message = result
            return result
        except Exception:
            self.logger.exception("Main agent message rewrite failed, fallback to user message")
            self.current_message = user_message
            return user_message

    def set_current_message(self, message: str) -> None:
        self.current_message = message

    def record_codex_exchange(self, *, codex_task: str, codex_result: dict[str, Any]) -> None:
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
        self.codex_session_manager.add_messages(
            [
                {"role": "user", "content": (codex_task or "").strip()},
                {"role": "assistant", "content": output},
            ]
        )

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
        )

    @staticmethod
    def extract_user_prompt(decision: dict[str, Any]) -> str:
        value = decision.get("user_prompt")
        if isinstance(value, str):
            return value.strip()
        fallback = decision.get("prompt")
        if isinstance(fallback, str):
            return fallback.strip()
        return ""

    def get_user_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.user_session_manager.get_recent(count if count is not None else self.session_limit)

    def get_codex_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.codex_session_manager.get_recent(count if count is not None else self.codex_session_limit)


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


class AgentLoopRunner:
    def __init__(
        self,
        *,
        main_agent_loop: MainAgentLoop,
        queues: Any,
        request_input: Any,
        emit_event: Any,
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
        self.main_agent_loop = main_agent_loop
        self.queues = queues
        self.request_input = request_input
        self.emit_event = emit_event
        self.run_codex_exec = run_codex_exec
        self.merge_codex_worktree = merge_codex_worktree
        self.freeze_activity_summary = freeze_activity_summary
        self.new_activity_summary = new_activity_summary
        self.format_activity_summary = format_activity_summary
        self.format_token_usage = format_token_usage
        self.build_round_messages = build_round_messages
        self.resolve_conversation_log_path = resolve_conversation_log_path
        self.write_conversation_log = write_conversation_log
        self.append_prompt_history = append_prompt_history
        self.task_cancelled_history_entry = task_cancelled_history_entry

    def _push_render_input(self, raw: str | None) -> None:
        if raw is None:
            self.queues.push_exit()
            return
        if raw.strip() == "/merge":
            self.queues.push_merge()
            return
        self.queues.push_task(raw)

    def _request_render_message(self, kind: str, seed: str | None = None) -> Any:
        self.emit_event("request_input", {"kind": kind})
        raw = seed if seed is not None else self.request_input(kind)
        self._push_render_input(raw)
        return self.queues.pop_render_to_agent()

    def run(
        self,
        *,
        initial_message_seed: str | None,
        active_session_id: str | None,
    ) -> dict[str, Any]:
        runtime = self.main_agent_loop.runtime_config
        if runtime is None:
            raise ValueError("MainAgentLoop.runtime_config is required for AgentLoopRunner")
        repo_path = Path(runtime.repo_path)
        codex_bin = runtime.codex_bin
        codex_model = runtime.codex_model
        skip_git_repo_check = runtime.skip_git_repo_check
        full_auto = runtime.full_auto
        use_git_worktree = runtime.use_git_worktree
        proxy_env = runtime.proxy_env
        clear_proxy_env = runtime.clear_proxy_env
        codex_timeout_seconds = runtime.codex_timeout_seconds
        max_rounds = runtime.max_rounds
        conversation_log_arg = runtime.conversation_log
        commit_message_model = runtime.commit_message_model
        commit_message_api_key = runtime.api_key
        commit_message_base_url = runtime.base_url

        goal = ""
        current_message = ""
        final_status = "no_task"
        exit_code = 1
        worktree_session: dict[str, Any] | None = None
        session_round_count = 0
        statusline_total_tokens = 0

        sla_session_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()

        conversation_log_path = Path(conversation_log_arg).resolve()
        conversation_session = SessionManager(
            max_messages=1,
            auto_flush=True,
            write_conversation_log=self.write_conversation_log,
        )
        conversation_session.start_conversation(
            repo_path=str(repo_path),
            goal=goal,
            status="running",
            codex_session_id=active_session_id,
            sla_session_id=sla_session_id,
            max_rounds=max_rounds,
            created_at=created_at,
        )
        conversation_log_path = conversation_session.sync_conversation_log_path(
            path_text=conversation_log_arg,
            resolve_conversation_log_path=self.resolve_conversation_log_path,
            session_id=sla_session_id,
        )
        conversation_session.flush()

        self.emit_event(
            "statusline_update",
            {
                "worktree_session": worktree_session,
                "total_tokens": statusline_total_tokens,
            },
        )

        def _refresh_statusline() -> None:
            self.emit_event(
                "statusline_update",
                {
                    "worktree_session": worktree_session,
                    "total_tokens": statusline_total_tokens,
                },
            )

        def _merge_if_requested(trigger: str) -> None:
            nonlocal worktree_session
            merge_result = self.merge_codex_worktree(
                base_repo_path=repo_path,
                worktree_session=worktree_session,
            )
            if merge_result.get("merged"):
                self.emit_event(
                    "worktree_merged",
                    {"trigger": trigger, "merged_branch": merge_result.get("merged_branch")},
                )
                worktree_session = None
                _refresh_statusline()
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

        next_message_seed = initial_message_seed
        try:
            while True:
                incoming = self._request_render_message("task", next_message_seed)
                next_message_seed = None

                if incoming.kind == "exit":
                    if not conversation_session.has_rounds():
                        self.emit_event("plain_text", {"text": "No message provided."})
                        return {"exit_code": 2, "conversation_log_path": str(conversation_log_path), "latest_session_id": active_session_id}
                    final_status = "stopped_by_user"
                    exit_code = 0
                    break
                if incoming.kind == "merge":
                    _merge_if_requested("/merge")
                    continue
                user_message = incoming.text or ""

                goal = user_message
                current_message = self.main_agent_loop.explain_user_message(user_message=user_message, goal=goal)
                session_round_count = 0
                final_status = "max_rounds_reached"
                exit_code = 1
                self.emit_event("main_agent_message", {"message": current_message})

                try:
                    while True:
                        if session_round_count >= max_rounds:
                            break
                        session_round_count += 1
                        round_number = session_round_count
                        self.emit_event("round_message", {"round": round_number, "message": current_message})

                        codex_result = self.run_codex_exec(
                            task=current_message,
                            repo_path=repo_path,
                            codex_bin=codex_bin,
                            codex_model=codex_model,
                            skip_git_repo_check=skip_git_repo_check,
                            full_auto=full_auto,
                            proxy_env=proxy_env,
                            clear_proxy_env=clear_proxy_env,
                            use_git_worktree=use_git_worktree,
                            timeout_seconds=codex_timeout_seconds,
                            commit_message_api_key=commit_message_api_key,
                            commit_message_base_url=commit_message_base_url,
                            commit_message_model=commit_message_model,
                            resume_session_id=active_session_id,
                            worktree_session=worktree_session,
                        )

                        if isinstance(codex_result.get("worktree_session"), dict):
                            worktree_session = codex_result["worktree_session"]
                        round_session_id = SessionManager.normalize_session_id(codex_result.get("session_id")) or active_session_id
                        if round_session_id:
                            active_session_id = round_session_id

                        statusline_total_tokens += _extract_total_tokens(codex_result.get("token_usage"))
                        _refresh_statusline()

                        self.emit_event(
                            "round_codex_returncode",
                            {"round": round_number, "returncode": codex_result["returncode"]},
                        )
                        if codex_result["final_message"]:
                            self.emit_event(
                                "round_codex_final",
                                {"round": round_number, "final": codex_result["final_message"]},
                            )
                        elif codex_result["stderr"]:
                            self.emit_event(
                                "round_codex_stderr_tail",
                                {
                                    "round": round_number,
                                    "stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
                                },
                            )

                        self.main_agent_loop.record_codex_exchange(codex_task=current_message, codex_result=codex_result)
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
                            goal=goal,
                            last_task=current_message,
                            codex_result=codex_result,
                        )
                        self.emit_event(
                            "round_judge",
                            {"round": round_number, "decision": json.dumps(decision, ensure_ascii=False)},
                        )
                        judge_user_prompt = self.main_agent_loop.extract_user_prompt(decision)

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
                            "messages": self.build_round_messages(current_message, codex_result, decision),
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
                            path_text=conversation_log_arg,
                            resolve_conversation_log_path=self.resolve_conversation_log_path,
                            session_id=sla_session_id,
                        )
                        if resolved_running_path != conversation_log_path:
                            conversation_log_path = resolved_running_path
                            conversation_session.flush()

                        if decision["done"]:
                            if judge_user_prompt:
                                self.emit_event("judge_user_prompt", {"prompt": judge_user_prompt})
                            while True:
                                follow_up = self._request_render_message("next_task_after_done")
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
                                current_message = self.main_agent_loop.explain_user_message(user_message=next_goal, goal=goal)
                                self.emit_event("main_agent_message", {"message": current_message})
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
                            self.emit_event("plain_text", {"text": "\nStop: judge did not provide next_message/next_task."})
                            final_status = "missing_next_task"
                            exit_code = 1
                            break
                        current_message = self.main_agent_loop.explain_user_message(user_message=next_message, goal=goal)
                        self.emit_event("main_agent_message", {"message": current_message})
                        self.main_agent_loop.set_current_message(current_message)
                except KeyboardInterrupt:
                    self.append_prompt_history("task", self.task_cancelled_history_entry)
                    self.emit_event("plain_text", {"text": "\nLoop interrupted by Ctrl+C. Returning to task prompt."})
                    session_round_count = 0
                    continue

                if final_status == "max_rounds_reached":
                    self.emit_event("plain_text", {"text": "\nStop: reached max rounds."})
                session_round_count = 0
                break
        finally:
            self.emit_event("statusline_clear", {})

        latest_session_id = conversation_session.resolve_latest_session_id(active_session_id)
        conversation_session.update_conversation(
            goal=goal,
            status=final_status,
            codex_session_id=latest_session_id,
        )
        resolved_final_path = conversation_session.sync_conversation_log_path(
            path_text=conversation_log_arg,
            resolve_conversation_log_path=self.resolve_conversation_log_path,
            session_id=sla_session_id,
        )
        if resolved_final_path != conversation_log_path:
            conversation_log_path = resolved_final_path
        conversation_session.flush()
        conversation_session.get_conversation_payload()
        self.emit_event("conversation_log_written", {"path": str(conversation_log_path)})
        self.emit_event("conversation_json_endpoint", {})

        return {
            "exit_code": exit_code,
            "conversation_log_path": str(conversation_log_path),
            "latest_session_id": latest_session_id,
        }
