from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from agents import Agent, Runner, function_tool

from .codex_cli import CodexWorkerPool


@dataclass
class ManagerRuntime:
    pool: CodexWorkerPool
    manager_instructions: Optional[str] = None
    manager_models: Optional[list[str]] = None
    model_strategy: str = "round_robin"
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


def build_manager_agent(runtime: ManagerRuntime, model: Optional[str] = None) -> Agent:
    @function_tool
    def worker_status() -> str:
        """Return all worker session statuses."""
        return json.dumps(runtime.pool.status(), ensure_ascii=False, indent=2)

    @function_tool
    def dispatch_task(task: str, worker_id: int | None = None, timeout_seconds: int = 1800) -> str:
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
        payload: dict[str, Any] = {
            "worker_id": result.worker_id,
            "session_id": result.session_id,
            "returncode": result.returncode,
            "final_message": result.final_message,
            "stderr_tail": result.stderr.splitlines()[-20:],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @function_tool
    def broadcast_task(task: str, timeout_seconds: int = 1800) -> str:
        """Send the same task to all workers and return aggregated results."""
        try:
            results = runtime.pool.broadcast(task=task, timeout_seconds=timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - tool should return structured errors
            return json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2)
        payload = [
            {
                "worker_id": r.worker_id,
                "session_id": r.session_id,
                "returncode": r.returncode,
                "final_message": r.final_message,
                "stderr_tail": r.stderr.splitlines()[-20:],
            }
            for r in results
        ]
        return json.dumps(payload, ensure_ascii=False, indent=2)

    instructions = runtime.manager_instructions or (
        "You manage a pool of Codex workers.\n"
        "Always use tools for execution.\n"
        "Before dispatching work, call worker_status when session mapping is relevant.\n"
        "For normal tasks, use dispatch_task.\n"
        "Use broadcast_task only when the user explicitly wants all workers to do the same thing.\n"
        "Summarize worker outputs and surface command failures clearly."
    )

    return Agent(
        name="Codex Supervisor Agent",
        instructions=instructions,
        model=model,
        tools=[worker_status, dispatch_task, broadcast_task],
    )


async def run_manager_turn(runtime: ManagerRuntime, user_input: str) -> str:
    models = [m for m in (runtime.manager_models or []) if m]
    if not models:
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
