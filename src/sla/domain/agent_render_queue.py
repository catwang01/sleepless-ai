from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RenderToAgentEventType(str, Enum):
    TASK = "task"
    MERGE = "merge"
    EXIT = "exit"


class RenderToAgentEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: RenderToAgentEventType
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @model_validator(mode="after")
    def _validate_task_payload(self) -> RenderToAgentEvent:
        if self.type is RenderToAgentEventType.TASK:
            text = self.data.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("task event requires non-empty data.text")
        return self

    @classmethod
    def task(cls, text: str) -> "RenderToAgentEvent":
        return cls(type=RenderToAgentEventType.TASK, data={"text": text})

    @classmethod
    def merge(cls, trigger: str = "/merge") -> "RenderToAgentEvent":
        return cls(type=RenderToAgentEventType.MERGE, data={"trigger": trigger})

    @classmethod
    def exit(cls) -> "RenderToAgentEvent":
        return cls(type=RenderToAgentEventType.EXIT)


class AgentToRenderMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event: str
    payload: dict[str, Any] = Field(default_factory=dict)
    channel: Literal["stdout", "stderr"] = "stdout"


class AgentRenderObserver(Protocol):
    def on_event(self, message: AgentToRenderMessage) -> None: ...


class AgentRenderQueue(Protocol):
    def push(self, event: RenderToAgentEvent) -> None: ...

    def pop_render_to_agent(self) -> RenderToAgentEvent: ...

    def emit_event(
        self,
        event: str,
        payload: dict[str, Any] | None = None,
        *,
        channel: Literal["stdout", "stderr"] = "stdout",
    ) -> None: ...

    def subscribe(self, observer: AgentRenderObserver) -> None: ...

    def drain_agent_to_render(self) -> list[AgentToRenderMessage]: ...
