from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sla.domain.session_ref import SessionRef


LOGGER = logging.getLogger(__name__)


def build_session_key(sla_session_id: str, session_type: str) -> str:
    if not sla_session_id or not sla_session_id.strip():
        raise ValueError("sla_session_id is required for session key generation")
    if not session_type or not session_type.strip():
        raise ValueError("session_type is required for session key generation")
    return f"{sla_session_id.strip()}:{session_type.strip()}"


def resolve_session_split_paths(conversation_log_path: Path | str) -> tuple[Path, Path]:
    if isinstance(conversation_log_path, str) and not conversation_log_path.strip():
        raise ValueError("conversation_log_path is required")
    base = Path(conversation_log_path)
    resolved_base = base.resolve()
    stem = resolved_base.stem
    parent = resolved_base.parent
    user_path = parent / f"{stem}-main_user.json"
    subagent_path = parent / f"{stem}-main_subagent.json"
    return user_path.resolve(), subagent_path.resolve()


def resolve_conversation_log_path(
    path_text: str,
    rounds: list[dict[str, Any]],
    session: dict[str, Any] | None = None,
) -> Path:
    _ = rounds
    resolved_session = SessionRef.try_from_dict(session) if isinstance(session, dict) else None

    session_id = resolved_session.session_id if resolved_session else None
    timestamp = resolved_session.init_time if resolved_session else datetime.now(timezone.utc).strftime("%Y-%m-%d-%H-%M")
    path = Path(path_text)
    requires_session_id = "{session_id}" in path_text or not path.suffix or path.name == "conversation.json"

    if requires_session_id and not session_id:
        raise ValueError("Session id is required to resolve conversation log path")

    filename = resolved_session.resolve_log_filename(suffix=".json") if resolved_session else f"{timestamp}-{session_id}.json"

    if "{session_id}" in path_text or "{timestamp}" in path_text or "{init_time}" in path_text:
        return Path(
            path_text.replace("{session_id}", session_id or "")
            .replace("{timestamp}", timestamp)
            .replace("{init_time}", timestamp)
        ).resolve()

    if not path.suffix:
        return (path / filename).resolve()

    if path.name == "conversation.json":
        return path.with_name(filename).resolve()

    return path.resolve()


def read_latest_session_ref_from_conversation_log(path: Path) -> dict[str, str] | None:
    resolved = SessionRef.load_from_conversation_log(path)
    if resolved is None:
        return None
    return resolved.to_dict()


def read_latest_session_id_from_conversation_log(path: Path) -> str | None:
    return SessionRef.load_session_id_from_conversation_log(path)


def normalize_worktree_session(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    path_value = value.get("path")
    branch_value = value.get("branch")
    if not isinstance(path_value, str) or not path_value.strip():
        return None
    if not isinstance(branch_value, str) or not branch_value.strip():
        return None
    normalized: dict[str, Any] = {
        "path": path_value.strip(),
        "branch": branch_value.strip(),
    }
    session_id = value.get("session_id")
    if isinstance(session_id, str) and session_id.strip():
        normalized["session_id"] = session_id.strip()
    return normalized


def read_latest_worktree_session_from_conversation_log(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if not isinstance(payload, dict):
        return None

    system_state = payload.get("system_state")
    if isinstance(system_state, dict):
        current_path = system_state.get("current_worktree_path")
        worktrees = system_state.get("worktrees")
        if isinstance(current_path, str) and current_path.strip() and isinstance(worktrees, dict):
            current_worktree = normalize_worktree_session(worktrees.get(current_path))
            if current_worktree is not None:
                return current_worktree

    top_level = normalize_worktree_session(payload.get("worktree_session"))
    if top_level is not None:
        return top_level

    session = payload.get("session")
    if isinstance(session, dict):
        metadata = session.get("metadata")
        if isinstance(metadata, dict):
            from_metadata = normalize_worktree_session(metadata.get("active_worktree_session"))
            if from_metadata is not None:
                return from_metadata

    return None


def resolve_session_data_path(*, storage_dir: Path, session_id: str, init_time: str, suffix: str = ".dat") -> Path:
    return SessionRef.create(session_id=session_id, init_time=init_time).resolve_path(storage_dir=storage_dir, suffix=suffix)


def resolve_resume_session_data_path(
    resume_value: str | None,
    *,
    storage_dir: Path,
    suffix: str = ".dat",
) -> Path | None:
    if resume_value is None:
        return None

    value = resume_value.strip()
    if not value:
        return None

    candidate = Path(value).expanduser()
    if not candidate.exists() or not candidate.is_file():
        return None

    resolved_session = SessionRef.load_from_conversation_log(candidate)
    if resolved_session is None:
        return None

    resolved = resolved_session.resolve_path(storage_dir=storage_dir, suffix=suffix)
    if not resolved.exists() or not resolved.is_file():
        return None
    return resolved


def resolve_resume_session_id(resume_value: str | None) -> str | None:
    if resume_value is None:
        return None
    value = resume_value.strip()
    if not value:
        return None

    candidate = Path(value).expanduser()
    if candidate.exists() and candidate.is_file():
        resolved = read_latest_session_id_from_conversation_log(candidate)
        LOGGER.debug("Resolved resume session id from %s: %s", candidate, resolved or "missing")
        if resolved:
            return resolved
        return None

    return value


def write_conversation_log(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


__all__ = [
    "build_session_key",
    "resolve_session_split_paths",
    "resolve_conversation_log_path",
    "read_latest_session_ref_from_conversation_log",
    "read_latest_session_id_from_conversation_log",
    "read_latest_worktree_session_from_conversation_log",
    "normalize_worktree_session",
    "resolve_session_data_path",
    "resolve_resume_session_data_path",
    "resolve_resume_session_id",
    "write_conversation_log",
]
