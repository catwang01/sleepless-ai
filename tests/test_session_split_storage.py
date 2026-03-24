from pathlib import Path
from typing import Any

import pytest

from sla.infrastructure.session_manager import SessionManager
from sla.infrastructure.session_store import build_session_key, resolve_session_split_paths


def test_build_session_key_returns_expected_format() -> None:
    assert build_session_key("sla-123", "main_user") == "sla-123:main_user"


def test_build_session_key_trims_whitespace() -> None:
    assert build_session_key("  sla-123  ", "  main_user  ") == "sla-123:main_user"


def test_build_session_key_requires_session_id() -> None:
    with pytest.raises(ValueError, match="sla_session_id is required"):
        build_session_key("", "main_subagent")


def test_build_session_key_requires_session_type() -> None:
    with pytest.raises(ValueError, match="session_type is required"):
        build_session_key("sla-123", "   ")


def test_resolve_session_split_paths_uses_base_stem(tmp_path: Path) -> None:
    base = tmp_path / "logs" / "conversation.json"
    base.parent.mkdir(parents=True)
    base.write_text("{}", encoding="utf-8")

    user_path, subagent_path = resolve_session_split_paths(base)

    assert user_path == (base.parent / "conversation-main_user.json").resolve()
    assert subagent_path == (base.parent / "conversation-main_subagent.json").resolve()


def test_resolve_session_split_paths_accepts_str(tmp_path: Path) -> None:
    base = tmp_path / "session-2026.json"
    base.write_text("{}", encoding="utf-8")

    user_path, subagent_path = resolve_session_split_paths(str(base))

    expected_user = (tmp_path / "session-2026-main_user.json").resolve()
    expected_subagent = (tmp_path / "session-2026-main_subagent.json").resolve()

    assert user_path == expected_user
    assert subagent_path == expected_subagent


def test_resolve_session_split_paths_rejects_blank_str() -> None:
    with pytest.raises(ValueError, match="conversation_log_path is required"):
        resolve_session_split_paths("   ")


def test_session_manager_round_records_split_storage(tmp_path: Path) -> None:
    captured: dict[str, dict[str, Any]] = {}

    def record(path: Path, payload: dict[str, Any]) -> None:
        name = path.name
        if name.endswith("-main_user.json"):
            captured["main_user"] = payload
        elif name.endswith("-main_subagent.json"):
            captured["main_subagent"] = payload

    manager = SessionManager(
        max_messages=4,
        conversation_log_path=tmp_path / "conversation.json",
        auto_flush=True,
        write_conversation_log=record,
    )

    sla_session_id = "sla-test"
    codex_session_id = "codex-test"
    manager.start_conversation(
        repo_path=str(tmp_path),
        goal="integration",
        status="running",
        codex_session_id=codex_session_id,
        sla_session_id=sla_session_id,
        max_rounds=1,
    )

    manager.record_round(
        round_record={
            "round": 1,
            "message": "run split storage",
            "codex_returncode": 0,
            "codex_final_message": "done",
            "judge_decision": {"done": True},
            "judge_user_prompt": "final response",
            "session_id": codex_session_id,
            "codex_token_usage": {"input_tokens": 3, "output_tokens": 8, "total_tokens": 11},
            "messages": [
                {"role": "assistant", "content": "subagent message", "timestamp": "2026-03-24T00:00:00Z"},
            ],
        },
        goal="integration",
        status="running",
        codex_session_id=codex_session_id,
    )

    assert "main_user" in captured
    assert "main_subagent" in captured
    user_payload = captured["main_user"]
    sub_payload = captured["main_subagent"]

    assert user_payload["entries"]
    assert sub_payload["entries"]

    expected_user_key = build_session_key(sla_session_id, "main_user")
    expected_sub_key = build_session_key(sla_session_id, "main_subagent")

    user_meta = user_payload["metadata"]
    sub_meta = sub_payload["metadata"]

    assert user_meta["session_key"] == expected_user_key
    assert user_meta["session_type"] == "main_user"
    assert sub_meta["session_key"] == expected_sub_key
    assert sub_meta["session_type"] == "main_subagent"

    linked = user_meta["linked_session_keys"]
    assert linked == [expected_sub_key]
    assert linked.count(expected_sub_key) == 1
    assert sub_meta["linked_session_keys"] == [expected_user_key]

    assert [entry["role"] for entry in user_payload["entries"]] == ["user", "main_agent"]
    assert [entry["content"] for entry in user_payload["entries"]] == ["run split storage", "final response"]
    assert [entry["role"] for entry in sub_payload["entries"]] == ["main_agent", "subagent"]
    assert [entry["content"] for entry in sub_payload["entries"]] == ["run split storage", "done"]
