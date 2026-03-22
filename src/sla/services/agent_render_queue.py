from __future__ import annotations

from queue import Queue
from typing import Literal

from pydantic import BaseModel, ConfigDict


class RenderToAgentMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["task", "merge", "exit"]
    text: str | None = None


class AgentToRenderMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    channel: Literal["stdout", "stderr"]
    text: str


class AgentRenderQueues:
    """Bidirectional in-process message queues between render and agent loop."""

    def __init__(self) -> None:
        self.render_to_agent: Queue[RenderToAgentMessage] = Queue()
        self.agent_to_render: Queue[AgentToRenderMessage] = Queue()

    def push_task(self, text: str) -> None:
        self.render_to_agent.put(RenderToAgentMessage(kind="task", text=text))

    def push_merge(self) -> None:
        self.render_to_agent.put(RenderToAgentMessage(kind="merge"))

    def push_exit(self) -> None:
        self.render_to_agent.put(RenderToAgentMessage(kind="exit"))

    def pop_render_to_agent(self) -> RenderToAgentMessage:
        return self.render_to_agent.get()

    def emit_stdout(self, text: str) -> None:
        self.agent_to_render.put(AgentToRenderMessage(channel="stdout", text=text))

    def emit_stderr(self, text: str) -> None:
        self.agent_to_render.put(AgentToRenderMessage(channel="stderr", text=text))

    def drain_agent_to_render(self) -> list[AgentToRenderMessage]:
        drained: list[AgentToRenderMessage] = []
        while not self.agent_to_render.empty():
            drained.append(self.agent_to_render.get())
        return drained
