from __future__ import annotations

from pathlib import Path

from sla.domain.entities.session import Session, SessionStatus, WorktreeInfo
from sla.domain.repositories.session_repository import SessionRepository


def test_session_repository_save_and_load_roundtrip(tmp_path: Path) -> None:
    repo = SessionRepository(tmp_path)
    session = Session(
        session_id="sess_001",
        worktree=WorktreeInfo(path="/tmp/w1", branch="codex-loop-1", base_branch="main"),
        status=SessionStatus.ACTIVE,
        metadata={"owner": "unit"},
    )

    repo.save(session)
    loaded = repo.load("sess_001")

    assert loaded is not None
    assert loaded.session_id == "sess_001"
    assert loaded.worktree is not None
    assert loaded.worktree.path == "/tmp/w1"
    assert loaded.worktree.branch == "codex-loop-1"
    assert loaded.status is SessionStatus.ACTIVE
    assert loaded.metadata["owner"] == "unit"


def test_session_repository_resume_scenario_preserves_worktree_info(tmp_path: Path) -> None:
    repo = SessionRepository(tmp_path)
    repo.save(
        Session(
            session_id="sess_resume",
            worktree=WorktreeInfo(path="/tmp/worktree-resume", branch="codex-loop-resume", base_branch="main"),
            status=SessionStatus.ACTIVE,
        )
    )

    resumed = repo.load("sess_resume")

    assert resumed is not None
    assert resumed.worktree is not None
    assert resumed.worktree.path == "/tmp/worktree-resume"
    assert resumed.worktree.branch == "codex-loop-resume"


def test_session_repository_lists_and_deletes_sessions(tmp_path: Path) -> None:
    repo = SessionRepository(tmp_path)
    repo.save(Session(session_id="sess_a", status=SessionStatus.CLOSED))
    repo.save(Session(session_id="sess_b", status=SessionStatus.MERGED))

    all_ids = [item.session_id for item in repo.list_all()]
    assert all_ids == ["sess_a", "sess_b"]

    repo.delete("sess_a")
    assert repo.load("sess_a") is None
    assert [item.session_id for item in repo.list_all()] == ["sess_b"]

