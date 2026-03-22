from __future__ import annotations

from pathlib import Path
from typing import Any


def _resolve_statusline_worktree_name(repo_path: Path, worktree_session: dict[str, Any] | None) -> str:
    if isinstance(worktree_session, dict):
        path_value = worktree_session.get("path")
        if isinstance(path_value, str) and path_value.strip():
            name = Path(path_value).name.strip()
            if name:
                return name
    return repo_path.name


def _render_statusline(
    worktree_name: str,
    total_tokens: int,
    codex_session_id: str | None,
    sla_session_id: str | None,
) -> str:
    codex_sid = codex_session_id or "-"
    sla_sid = sla_session_id or "-"
    return (
        f"[worktree: {worktree_name}] [tokens: {max(0, total_tokens)}] "
        f"[codex_sid: {codex_sid}] [sla_sid: {sla_sid}]"
    )
