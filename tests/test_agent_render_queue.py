from __future__ import annotations

import pytest
from pydantic import ValidationError

from sla.domain.agent_render_queue import RenderToAgentEvent, RenderToAgentEventType
from sla.services.in_memory_agent_render_queue import InMemoryAgentRenderQueue


def test_render_to_agent_event_task_requires_non_empty_text() -> None:
    with pytest.raises(ValidationError):
        RenderToAgentEvent(type=RenderToAgentEventType.TASK, data={})

    with pytest.raises(ValidationError):
        RenderToAgentEvent(type=RenderToAgentEventType.TASK, data={"text": "  "})


def test_render_to_agent_event_factory_helpers_build_expected_shape() -> None:
    task = RenderToAgentEvent.task("run tests")
    merge = RenderToAgentEvent.merge()
    exit_event = RenderToAgentEvent.exit()

    assert task.type is RenderToAgentEventType.TASK
    assert task.data == {"text": "run tests"}
    assert merge.type is RenderToAgentEventType.MERGE
    assert merge.data == {"trigger": "/merge"}
    assert exit_event.type is RenderToAgentEventType.EXIT
    assert exit_event.data == {}


def test_in_memory_agent_render_queue_uses_single_push_event_entry() -> None:
    queue = InMemoryAgentRenderQueue()
    event = RenderToAgentEvent.task("ship it")

    queue.push(event)

    popped = queue.pop_render_to_agent()
    assert popped == event


def test_in_memory_agent_render_queue_notifies_observers_on_emit() -> None:
    queue = InMemoryAgentRenderQueue()
    seen: list[tuple[str, dict[str, object]]] = []

    class _Observer:
        def on_event(self, message) -> None:  # noqa: ANN001
            seen.append((message.event, message.payload))

    queue.subscribe(_Observer())

    queue.emit_event("round_message", {"round": 1})

    assert seen == [("round_message", {"round": 1})]
