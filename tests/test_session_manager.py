from __future__ import annotations

import json
from pathlib import Path

from sla.services import SessionManager


def test_session_manager_keeps_recent_message_history() -> None:
    manager = SessionManager(max_messages=2)

    manager.add_message(role="user", content="u1")
    manager.add_message(role="assistant", content="a1")
    manager.add_message(role="user", content="u2")

    assert manager.get_recent() == [
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
    ]


def test_session_manager_auto_flushes_conversation_updates(tmp_path: Path) -> None:
    path = tmp_path / "conversation.json"
    manager = SessionManager(max_messages=1, conversation_log_path=path, auto_flush=True)

    manager.start_conversation(
        repo_path=str(tmp_path),
        goal="goal",
        status="running",
        codex_session_id=None,
        sla_session_id="sla_001",
        max_rounds=3,
    )
    manager.record_round(
        {
            "round": 1,
            "message": "task-1",
            "codex_returncode": 0,
            "session_id": "sess_001",
            "session_id_missing": False,
            "codex_final_message": "done",
            "codex_stderr_tail": "",
            "judge_decision": {"done": False, "next_task": "task-2"},
            "judge_user_prompt": "continue",
            "messages": [
                {"role": "user", "content": "task-1"},
                {"role": "main agent", "content": "done"},
            ],
        },
        goal="goal",
        status="running",
        codex_session_id="sess_001",
        codex_token_usage_total={"total_tokens": 10},
        presentation={"rounds": [{"round": 1}]},
    )
    manager.update_conversation(
        goal="goal",
        status="done",
        codex_session_id="sess_001",
        codex_token_usage_total={"total_tokens": 10},
        presentation={"rounds": [{"round": 1}]},
    )

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["status"] == "done"
    assert payload["codex_session_id"] == "sess_001"
    assert payload["rounds"][0]["message"] == "task-1"
    assert payload["session"]["entries"][0]["content"] == "task-1"
    assert payload["session"]["entries"][2]["content"] == "done"


def test_session_manager_persists_session_ref_with_init_time() -> None:
    manager = SessionManager(max_messages=1, auto_flush=False)

    manager.start_conversation(
        repo_path=".",
        goal="goal",
        status="running",
        codex_session_id=None,
        sla_session_id="sla_001",
        max_rounds=1,
        created_at="2026-03-22T03:04:05+00:00",
    )

    payload = manager.get_conversation_payload()
    assert payload["session_ref"] == {
        "id": "sla_001",
        "session_id": "sla_001",
        "init_time": "2026-03-22-03-04",
    }
    assert payload["session"]["metadata"]["session_ref"] == payload["session_ref"]


def test_sync_conversation_log_path_passes_stable_session_init_time(tmp_path: Path) -> None:
    manager = SessionManager(max_messages=1, auto_flush=False)
    captured_sessions: list[dict[str, object] | None] = []

    manager.start_conversation(
        repo_path=str(tmp_path),
        goal="goal",
        status="running",
        codex_session_id=None,
        sla_session_id="sla_001",
        max_rounds=1,
        created_at="2026-03-22T03:04:05+00:00",
    )

    def _fake_resolver(path_text: str, rounds: list[dict[str, object]], session: dict[str, object] | None) -> Path:
        _ = path_text
        _ = rounds
        captured_sessions.append(session)
        return tmp_path / "a.json"

    manager.sync_conversation_log_path(
        path_text=".sla/sessions",
        resolve_conversation_log_path=_fake_resolver,
        session_id="sla_001",
    )

    assert captured_sessions == [{"id": "sla_001", "session_id": "sla_001", "init_time": "2026-03-22-03-04"}]
