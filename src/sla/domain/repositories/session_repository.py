from __future__ import annotations

from pathlib import Path

from sla.domain.entities.session import Session


class SessionRepository:
    """File-backed storage for persistent session snapshots."""

    def __init__(self, storage_path: Path | str = ".sessions") -> None:
        self.storage_path = Path(storage_path)
        self.storage_path.mkdir(parents=True, exist_ok=True)

    def _session_path(self, session_id: str) -> Path:
        return self.storage_path / f"{session_id}.json"

    def save(self, session: Session) -> None:
        target = self._session_path(session.session_id)
        target.write_text(session.model_dump_json(indent=2), encoding="utf-8")

    def load(self, session_id: str) -> Session | None:
        target = self._session_path(session_id)
        if not target.exists() or not target.is_file():
            return None
        return Session.model_validate_json(target.read_text(encoding="utf-8"))

    def list_all(self) -> list[Session]:
        sessions: list[Session] = []
        for file_path in sorted(self.storage_path.glob("*.json")):
            if not file_path.is_file():
                continue
            sessions.append(Session.model_validate_json(file_path.read_text(encoding="utf-8")))
        return sessions

    def delete(self, session_id: str) -> None:
        target = self._session_path(session_id)
        if target.exists() and target.is_file():
            target.unlink()

