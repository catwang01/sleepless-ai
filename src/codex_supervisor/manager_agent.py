from __future__ import annotations

import json
from asyncio import to_thread
from dataclasses import dataclass
from typing import Any, Optional, cast

from openai import OpenAI

from .codex_cli import CodexWorkerPool

try:
    from agents import Agent, Runner, function_tool
except ModuleNotFoundError:  # pragma: no cover - exercised in minimal test envs
    Agent = Any  # type: ignore[assignment]
    Runner = None  # type: ignore[assignment]

    def function_tool(fn):  # type: ignore[no-redef]
        return fn


@dataclass
class ManagerRuntime:
    pool: CodexWorkerPool
    manager_instructions: Optional[str] = None
    manager_models: Optional[list[str]] = None
    model_strategy: str = "round_robin"
    api_style: str = "responses"
    manager_api_key: Optional[str] = None
    manager_base_url: Optional[str] = None
    _model_cursor: int = 0

    def next_model(self) -> Optional[str]:
        models = [m for m in (self.manager_models or []) if m]
        if not models:
            return None
        if self.model_strategy == "first":
            return models[0]
        idx = self._model_cursor % len(models)
        self._model_cursor += 1
        return models[idx]


def _worker_result_payload(result: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "role": "subagent",
        "worker_id": result.worker_id,
        "session_id": result.session_id,
        "session_id_missing": result.session_id_missing,
        "returncode": result.returncode,
        "token_usage": getattr(result, "token_usage", None),
        "final_message": result.final_message,
        "stderr_tail": result.stderr.splitlines()[-20:],
    }
    if result.session_id_missing:
        payload["error"] = "missing_session_id"
        payload["likely_cause"] = "worker output did not include a discoverable session id"
    return payload


def build_manager_agent(runtime: ManagerRuntime, model: Optional[str] = None) -> Agent:
    @function_tool
    def worker_status() -> str:
        """Return all worker session statuses."""
        return json.dumps(runtime.pool.status(), ensure_ascii=False, indent=2)

    @function_tool
    def dispatch_task(task: str, worker_id: int | None = None, timeout_seconds: int = 300) -> str:
        """Send a task to one worker. If worker_id is omitted, use round-robin scheduling."""
        try:
            result = runtime.pool.dispatch(task=task, worker_id=worker_id, timeout_seconds=timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - tool should return structured errors
            return json.dumps(
                {
                    "error": str(exc),
                    "worker_id": worker_id,
                },
                ensure_ascii=False,
                indent=2,
            )
        payload = _worker_result_payload(result)
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @function_tool
    def broadcast_task(task: str, timeout_seconds: int = 300) -> str:
        """Send the same task to all workers and return aggregated results."""
        try:
            results = runtime.pool.broadcast(task=task, timeout_seconds=timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - tool should return structured errors
            return json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2)
        payload = [_worker_result_payload(r) for r in results]
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @function_tool
    def finalize_worker(worker_id: int, commit_message: str | None = None) -> str:
        """Commit worker worktree changes and merge them back into the original repository."""
        try:
            result = runtime.pool.finalize_worker(worker_id=worker_id, commit_message=commit_message)
        except Exception as exc:  # noqa: BLE001 - tool should return structured errors
            return json.dumps(
                {
                    "error": str(exc),
                    "worker_id": worker_id,
                },
                ensure_ascii=False,
                indent=2,
            )
        return json.dumps(result, ensure_ascii=False, indent=2)

    instructions = runtime.manager_instructions or (
        "You manage a pool of Codex workers.\n"
        "Always use tools for execution.\n"
        "Before dispatching work, call worker_status when session mapping is relevant.\n"
        "For normal tasks, use dispatch_task.\n"
        "Use broadcast_task only when the user explicitly wants all workers to do the same thing.\n"
        "When a worker implementation is complete, call finalize_worker to commit and merge worktree changes.\n"
        "Every worker result must include session_id; if missing, treat as failure and retry once.\n"
        "Summarize worker outputs and surface command failures clearly."
    )

    return Agent(
        name="Codex Supervisor Agent",
        instructions=instructions,
        model=model,
        tools=[worker_status, dispatch_task, broadcast_task, finalize_worker],
    )


def _dispatch_task_local(runtime: ManagerRuntime, task: str, worker_id: int | None, timeout_seconds: int) -> str:
    try:
        result = runtime.pool.dispatch(task=task, worker_id=worker_id, timeout_seconds=timeout_seconds)
    except Exception as exc:  # noqa: BLE001
        return json.dumps(
            {
                "error": str(exc),
                "worker_id": worker_id,
            },
            ensure_ascii=False,
            indent=2,
        )
    payload = _worker_result_payload(result)
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _broadcast_task_local(runtime: ManagerRuntime, task: str, timeout_seconds: int) -> str:
    try:
        results = runtime.pool.broadcast(task=task, timeout_seconds=timeout_seconds)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2)
    payload = [_worker_result_payload(r) for r in results]
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _worker_status_local(runtime: ManagerRuntime) -> str:
    return json.dumps(runtime.pool.status(), ensure_ascii=False, indent=2)


def _finalize_worker_local(runtime: ManagerRuntime, worker_id: int, commit_message: str | None) -> str:
    try:
        result = runtime.pool.finalize_worker(worker_id=worker_id, commit_message=commit_message)
    except Exception as exc:  # noqa: BLE001
        return json.dumps(
            {
                "error": str(exc),
                "worker_id": worker_id,
            },
            ensure_ascii=False,
            indent=2,
        )
    return json.dumps(result, ensure_ascii=False, indent=2)


def _run_manager_turn_chat_completions(runtime: ManagerRuntime, user_input: str, model: Optional[str]) -> str:
    instructions = runtime.manager_instructions or (
        "You manage a pool of Codex workers.\n"
        "Always use tools for execution.\n"
        "Before dispatching work, call worker_status when session mapping is relevant.\n"
        "For normal tasks, use dispatch_task.\n"
        "Use broadcast_task only when the user explicitly wants all workers to do the same thing.\n"
        "When a worker implementation is complete, call finalize_worker to commit and merge worktree changes.\n"
        "Every worker result must include session_id; if missing, treat as failure and retry once.\n"
        "Summarize worker outputs and surface command failures clearly."
    )
    client = OpenAI(
        api_key=runtime.manager_api_key,
        base_url=runtime.manager_base_url,
    )
    chosen_model = model or runtime.next_model() or "gpt-5.4-mini"
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "worker_status",
                "description": "Return all worker session statuses.",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "dispatch_task",
                "description": "Send a task to one worker. If worker_id omitted, use round-robin.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "worker_id": {"type": ["integer", "null"]},
                        "timeout_seconds": {"type": "integer", "minimum": 1, "default": 300},
                    },
                    "required": ["task"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "broadcast_task",
                "description": "Send one task to all workers.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "timeout_seconds": {"type": "integer", "minimum": 1, "default": 300},
                    },
                    "required": ["task"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finalize_worker",
                "description": "Commit worker worktree changes and merge back to original repository.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "worker_id": {"type": "integer", "minimum": 1},
                        "commit_message": {"type": ["string", "null"]},
                    },
                    "required": ["worker_id"],
                    "additionalProperties": False,
                },
            },
        },
    ]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": instructions},
        {"role": "user", "content": user_input},
    ]
    for _ in range(8):
        resp = client.chat.completions.create(
            model=chosen_model,
            messages=cast(Any, messages),
            tools=cast(Any, tools),
            tool_choice="auto",
        )
        msg = resp.choices[0].message
        tool_calls = msg.tool_calls or []
        if not tool_calls:
            content = msg.content
            if isinstance(content, str):
                return content
            return json.dumps({"result": content}, ensure_ascii=False)

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [tc.model_dump() for tc in tool_calls],
            }
        )

        for tc in tool_calls:
            fn = getattr(tc, "function", None)
            if fn is None:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps({"error": "unsupported tool call type"}, ensure_ascii=False),
                    }
                )
                continue
            name = fn.name
            raw_args = fn.arguments or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {}

            if name == "worker_status":
                tool_result = _worker_status_local(runtime)
            elif name == "dispatch_task":
                tool_result = _dispatch_task_local(
                    runtime,
                    task=str(args.get("task", "")),
                    worker_id=args.get("worker_id"),
                    timeout_seconds=int(args.get("timeout_seconds", 300)),
                )
            elif name == "broadcast_task":
                tool_result = _broadcast_task_local(
                    runtime,
                    task=str(args.get("task", "")),
                    timeout_seconds=int(args.get("timeout_seconds", 300)),
                )
            elif name == "finalize_worker":
                tool_result = _finalize_worker_local(
                    runtime,
                    worker_id=int(args.get("worker_id", 0)),
                    commit_message=args.get("commit_message"),
                )
            else:
                tool_result = json.dumps({"error": f"unknown tool: {name}"}, ensure_ascii=False)

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": tool_result,
                }
            )

    return json.dumps({"error": "manager exceeded tool-call loop limit"}, ensure_ascii=False)


async def run_manager_turn(runtime: ManagerRuntime, user_input: str) -> str:
    models = [m for m in (runtime.manager_models or []) if m]
    if not models:
        if runtime.api_style == "chat_completions":
            return await to_thread(_run_manager_turn_chat_completions, runtime, user_input, None)
        if Runner is None:
            raise RuntimeError("openai-agents package is required when manager.api_style='responses'")
        agent = build_manager_agent(runtime, model=None)
        result = await Runner.run(agent, user_input)
        return str(result.final_output)

    attempted: list[str] = []
    errors: list[str] = []

    # Try each configured model at most once, enabling failover across providers/models.
    for _ in range(len(models)):
        model = runtime.next_model()
        if model is None:
            continue
        attempted.append(model)
        try:
            if runtime.api_style == "chat_completions":
                return await to_thread(_run_manager_turn_chat_completions, runtime, user_input, model)
            if Runner is None:
                raise RuntimeError("openai-agents package is required when manager.api_style='responses'")
            agent = build_manager_agent(runtime, model=model)
            result = await Runner.run(agent, user_input)
            return str(result.final_output)
        except Exception as exc:  # noqa: BLE001 - fail over to next model
            errors.append(f"{model}: {exc}")

    return json.dumps(
        {
            "error": "all manager models failed",
            "attempted_models": attempted,
            "errors": errors,
        },
        ensure_ascii=False,
        indent=2,
    )
