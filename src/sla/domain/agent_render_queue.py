from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class RenderToAgentMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["task", "merge", "exit"]
    text: str | None = None


class AgentToRenderMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event: str
    payload: dict[str, Any] = Field(default_factory=dict)
    channel: Literal["stdout", "stderr"] = "stdout"


class AgentRenderQueue(Protocol):
    def push_task(self, text: str) -> None: ...

    def push_merge(self) -> None: ...

    def push_exit(self) -> None: ...

    def pop_render_to_agent(self) -> RenderToAgentMessage: ...

    def emit_event(
        self,
        event: str,
        payload: dict[str, Any] | None = None,
        *,
        channel: Literal["stdout", "stderr"] = "stdout",
    ) -> None: ...

    def drain_agent_to_render(self) -> list[AgentToRenderMessage]: ...
