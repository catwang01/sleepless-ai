from __future__ import annotations

import json
from dataclasses import dataclass

from codex_supervisor.manager_agent import ManagerRuntime, _dispatch_task_local


@dataclass
class _FakeResult:
    worker_id: int
    session_id: str | None
    session_id_missing: bool
    returncode: int
    final_message: str
    stderr: str


class _FakePool:
    def __init__(self, result: _FakeResult) -> None:
        self._result = result

    def dispatch(self, task: str, worker_id: int | None, timeout_seconds: int):
        return self._result


def test_dispatch_payload_marks_missing_session_id() -> None:
    runtime = ManagerRuntime(
        pool=_FakePool(
            _FakeResult(
                worker_id=1,
                session_id=None,
                session_id_missing=True,
                returncode=0,
                final_message="done",
                stderr="stderr line",
            )
        )
    )

    payload = json.loads(_dispatch_task_local(runtime, task="t", worker_id=1, timeout_seconds=3))

    assert payload["role"] == "subagent"
    assert payload["worker_id"] == 1
    assert payload["session_id"] is None
    assert payload["session_id_missing"] is True
    assert payload["error"] == "missing_session_id"
