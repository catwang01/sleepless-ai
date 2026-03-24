from __future__ import annotations

import json
from pathlib import Path

from sla.infrastructure.session_manager import SessionManager
from sla.infrastructure.session_store import build_session_key, resolve_session_split_paths


def test_session_manager_keeps_recent_message_history() -> None:
    manager = SessionManager(max_messages=2)

    manager.add_message(role="user", content="u1")
    manager.add_message(role="assistant", content="a1")
    manager.add_message(role="user", content="u2")

    assert manager.get_recent() == [
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
    ]


def test_session_manager_persists_split_session_payloads_and_deduplicates_links(tmp_path: Path) -> None:
    path = tmp_path / "conversation.json"
    writes: list[tuple[Path, dict[str, object]]] = []

    def _write(path_value: Path, payload: dict[str, object]) -> None:
        path_value.parent.mkdir(parents=True, exist_ok=True)
        path_value.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        writes.append((path_value, payload))

    manager = SessionManager(
        max_messages=1,
        conversation_log_path=path,
        auto_flush=False,
        write_conversation_log=_write,
    )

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
    )
    manager.flush()
    manager.update_conversation(
        goal="goal",
        status="done",
        codex_session_id="sess_001",
    )
    manager.flush()

    payload = manager.get_conversation_payload()
    user_path, subagent_path = resolve_session_split_paths(path)
    user_payload = json.loads(user_path.read_text(encoding="utf-8"))
    subagent_payload = json.loads(subagent_path.read_text(encoding="utf-8"))
    split_write_paths = [write_path for write_path, _ in writes if write_path in {user_path, subagent_path}]

    assert payload["status"] == "done"
    assert payload["codex_session_id"] == "sess_001"
    assert len(payload["rounds"]) == 1
    assert payload["rounds"][0]["round"] == 1
    assert payload["rounds"][0]["messages"][0]["role"] == "user"
    assert "presentation" not in payload
    assert payload["session"]["entries"][0]["content"] == "task-1"
    assert payload["session"]["entries"][1]["content"] == "continue"

    assert user_path.exists()
    assert subagent_path.exists()
    assert split_write_paths[-4:] == [subagent_path, user_path, subagent_path, user_path]

    user_metadata = user_payload["metadata"]
    subagent_metadata = subagent_payload["metadata"]
    user_session_key = build_session_key("sla_001", "main_user")
    subagent_session_key = build_session_key("sla_001", "main_subagent")

    assert user_metadata["session_key"] == user_session_key
    assert user_metadata["session_type"] == "main_user"
    assert user_metadata["linked_session_keys"] == [subagent_session_key]
    assert subagent_metadata["session_key"] == subagent_session_key
    assert subagent_metadata["session_type"] == "main_subagent"
    assert subagent_metadata["linked_session_keys"] == [user_session_key]

    assert [entry["role"] for entry in user_payload["entries"]] == ["user", "main_agent"]
    assert [entry["content"] for entry in user_payload["entries"]] == ["task-1", "continue"]
    assert [entry["role"] for entry in subagent_payload["entries"]] == ["main_agent", "subagent"]
    assert [entry["content"] for entry in subagent_payload["entries"]] == ["task-1", "done"]
    assert all("nested_dialogues" not in entry for entry in user_payload["entries"])
    assert all("nested_dialogues" not in entry for entry in subagent_payload["entries"])


def test_record_round_preserves_existing_worktree_session_when_round_has_no_worktree_session(tmp_path: Path) -> None:
    path = tmp_path / "conversation.json"
    initial_worktree_session = {
        "path": "/tmp/worktree-a",
        "branch": "feat/session-split",
        "session_id": "sess_worktree_1",
    }
    manager = SessionManager(max_messages=1, conversation_log_path=path, auto_flush=False)

    manager.start_conversation(
        repo_path=str(tmp_path),
        goal="goal",
        status="running",
        codex_session_id="sess_001",
        sla_session_id="sla_001",
        max_rounds=2,
        worktree_session=initial_worktree_session,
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
    )
    manager.flush()

    payload = manager.get_conversation_payload()
    user_path, subagent_path = resolve_session_split_paths(path)
    user_payload = json.loads(user_path.read_text(encoding="utf-8"))
    subagent_payload = json.loads(subagent_path.read_text(encoding="utf-8"))

    assert payload["worktree_session"] == initial_worktree_session
    assert payload["system_state"]["current_worktree_path"] == initial_worktree_session["path"]
    assert payload["system_state"]["worktrees"][initial_worktree_session["path"]] == initial_worktree_session
    assert payload["session"]["metadata"]["active_worktree_session"] == initial_worktree_session
    assert user_payload["metadata"]["active_worktree_session"] == initial_worktree_session
    assert subagent_payload["metadata"]["active_worktree_session"] == initial_worktree_session


def test_record_round_clears_worktree_session_when_explicitly_none(tmp_path: Path) -> None:
    path = tmp_path / "conversation.json"
    initial_worktree_session = {
        "path": "/tmp/worktree-a",
        "branch": "feat/session-split",
        "session_id": "sess_worktree_1",
    }
    manager = SessionManager(max_messages=1, conversation_log_path=path, auto_flush=False)

    manager.start_conversation(
        repo_path=str(tmp_path),
        goal="goal",
        status="running",
        codex_session_id="sess_001",
        sla_session_id="sla_001",
        max_rounds=2,
        worktree_session=initial_worktree_session,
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
            "worktree_session": None,
            "messages": [
                {"role": "user", "content": "task-1"},
                {"role": "main agent", "content": "done"},
            ],
        },
        goal="goal",
        status="running",
        codex_session_id="sess_001",
    )
    manager.flush()

    payload = manager.get_conversation_payload()
    user_path, subagent_path = resolve_session_split_paths(path)
    user_payload = json.loads(user_path.read_text(encoding="utf-8"))
    subagent_payload = json.loads(subagent_path.read_text(encoding="utf-8"))

    assert payload["worktree_session"] is None
    assert payload["system_state"]["current_worktree_path"] is None
    assert payload["system_state"]["worktrees"] == {}
    assert payload["session"]["metadata"]["active_worktree_session"] is None
    assert user_payload["metadata"]["active_worktree_session"] is None
    assert subagent_payload["metadata"]["active_worktree_session"] is None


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
