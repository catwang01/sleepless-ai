from __future__ import annotations

from queue import Queue
from typing import Any, Literal

from sla.domain.agent_render_queue import AgentRenderObserver, AgentRenderQueue, AgentToRenderMessage, RenderToAgentEvent


class InMemoryAgentRenderQueue(AgentRenderQueue):
    """In-process queue from render input to agent plus event observer fanout."""

    def __init__(self) -> None:
        self.render_to_agent: Queue[RenderToAgentEvent] = Queue()
        self._observers: list[AgentRenderObserver] = []

    def push(self, event: RenderToAgentEvent) -> None:
        self.render_to_agent.put(event)

    def pop_render_to_agent(self) -> RenderToAgentEvent:
        return self.render_to_agent.get()

    def emit_event(
        self,
        event: str,
        payload: dict[str, Any] | None = None,
        *,
        channel: Literal["stdout", "stderr"] = "stdout",
    ) -> None:
        message = AgentToRenderMessage(event=event, payload=payload or {}, channel=channel)
        for observer in self._observers:
            observer.on_event(message)

    def subscribe(self, observer: AgentRenderObserver) -> None:
        self._observers.append(observer)
