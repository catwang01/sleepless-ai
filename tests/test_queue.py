from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module(name: str, relative_path: str):
    path = Path(__file__).resolve().parents[1] / relative_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


event_module = _load_module("models.event", "models/event.py")
queue_module = _load_module("models.queue", "models/queue.py")

Event = event_module.Event
EventType = event_module.EventType
EventQueue = queue_module.EventQueue


def test_push_accepts_any_event_and_dispatches_registered_handler() -> None:
    queue = EventQueue()
    seen: list[Event] = []
    queue.register_handler(EventType.MERGE, seen.append)

    merge_event = Event(type=EventType.MERGE, data={"branch": "feature/a", "target_branch": "main"})
    exit_event = Event(type=EventType.EXIT, data={"code": 0})

    queue.push(merge_event)
    queue.push(exit_event)

    assert queue.size() == 2
    assert seen == [merge_event]


def test_register_handler_can_be_replaced_for_same_event_type() -> None:
    queue = EventQueue()
    calls: list[str] = []

    queue.register_handler(EventType.TASK, lambda _event: calls.append("old"))
    queue.register_handler(EventType.TASK, lambda _event: calls.append("new"))

    queue.push(Event(type=EventType.TASK, data={"task_name": "do"}))

    assert calls == ["new"]
