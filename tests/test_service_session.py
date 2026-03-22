from __future__ import annotations

import json
from pathlib import Path

import pytest

from sla.domain.session_ref import SessionRef as Session


def test_session_save_and_load_roundtrip(tmp_path: Path) -> None:
    session = Session.create(session_id="sess_001", init_time="2026-03-22-12-30")
    path = tmp_path / "session.json"

    session.save(path)
    loaded = Session.load(path)

    assert loaded == session


def test_session_resolve_path_uses_id_and_init_time(tmp_path: Path) -> None:
    session = Session.create(session_id="sess_001", init_time="2026-03-22-12-30")

    resolved = session.resolve_path(storage_dir=tmp_path, suffix=".dat")

    assert resolved == (tmp_path / "sess_001_2026-03-22-12-30.dat").resolve()


def test_session_load_raises_when_file_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        Session.load(tmp_path / "missing.json")


def test_session_load_raises_for_invalid_init_time(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"session_id": "sess_001", "init_time": "2026/03/22 12:30"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Invalid session init_time format"):
        Session.load(path)


def test_session_load_raises_when_session_id_missing(tmp_path: Path) -> None:
    path = tmp_path / "missing-id.json"
    path.write_text(
        json.dumps({"init_time": "2026-03-22-12-30"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Field required"):
        Session.load(path)


def test_session_load_raises_when_init_time_missing(tmp_path: Path) -> None:
    path = tmp_path / "missing-init-time.json"
    path.write_text(
        json.dumps({"session_id": "sess_001"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Field required"):
        Session.load(path)


def test_session_load_from_conversation_log(tmp_path: Path) -> None:
    path = tmp_path / "conversation.json"
    path.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_001",
                    "init_time": "2026-03-22-12-30",
                }
            }
        ),
        encoding="utf-8",
    )

    session = Session.load_from_conversation_log(path)

    assert session == Session.create(session_id="sess_001", init_time="2026-03-22-12-30")


def test_session_load_session_id_from_conversation_log_returns_none_without_session_object(tmp_path: Path) -> None:
    path = tmp_path / "conversation.json"
    path.write_text(
        json.dumps(
            {
                "rounds": [
                    {"session_id": ""},
                    {"session_id": "sess_legacy_002"},
                ]
            }
        ),
        encoding="utf-8",
    )

    session_id = Session.load_session_id_from_conversation_log(path)

    assert session_id is None


def test_session_from_rounds_builds_session_with_provided_init_time() -> None:
    session = Session.from_rounds(
        [{"session_id": "sess_round_001"}],
        init_time="2026-03-22-13-00",
    )

    assert session == Session.create(session_id="sess_round_001", init_time="2026-03-22-13-00")


def test_session_load_from_conversation_log_returns_none_for_missing_fields(tmp_path: Path) -> None:
    path = tmp_path / "conversation-missing-fields.json"
    path.write_text(
        json.dumps(
            {
                "session": {"id": "sess_001"},
            }
        ),
        encoding="utf-8",
    )

    assert Session.load_from_conversation_log(path) is None
