from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_event_module():
    path = Path(__file__).resolve().parents[1] / "models" / "event.py"
    spec = importlib.util.spec_from_file_location("_event_module", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


event_module = _load_event_module()
Event = event_module.Event
EventType = event_module.EventType
ExitEvent = event_module.ExitEvent
MergeEvent = event_module.MergeEvent
TaskEvent = event_module.TaskEvent


def test_event_model_creates_and_serializes() -> None:
    event = Event(type=EventType.TASK, data={"task_name": "build-index"}, priority=2)

    payload = event.model_dump()
    assert payload["type"] == EventType.TASK
    assert payload["data"] == {"task_name": "build-index"}
    assert payload["priority"] == 2
    assert payload["id"]
    assert payload["timestamp"]


def test_specific_event_payload_models() -> None:
    merge = MergeEvent(branch="feature/login", message="merge feature")
    exit_event = ExitEvent(code=1, reason="shutdown")
    task = TaskEvent(task_name="sync", params={"force": True})

    assert merge.target_branch == "main"
    assert exit_event.code == 1
    assert task.params == {"force": True}
