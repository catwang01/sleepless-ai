from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class WorktreeRuntimeState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    branch: str
    session_id: str | None = None


class SystemState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_session_id: str | None = None
    current_worktree_path: str | None = None
    worktrees: dict[str, WorktreeRuntimeState] = Field(default_factory=dict)

